//! Shows each frame when its time plus the delay has come.

use crate::frames::{bytes, read_code, Frame, Shared};
use crate::{gpu, now};
use std::collections::VecDeque;
use std::sync::atomic::Ordering::Relaxed;
use windows::core::Result;
use windows::Win32::Foundation::HWND;
use windows::Win32::Graphics::Direct3D11::*;
use windows::Win32::Graphics::Dxgi::Common::DXGI_FORMAT_NV12;
use windows::Win32::Graphics::Dxgi::{IDXGISwapChain2, DXGI_FRAME_STATISTICS, DXGI_PRESENT};
use windows::Win32::System::Performance::QueryPerformanceFrequency;
use windows::Win32::System::Threading::WaitForSingleObject;

/// Frames are shown one after another while they are this close to their ideal time (100 ns). It covers a single late frame, as Whisper
/// causes about once a second. A lasting offset is corrected by `Picker::centre`.
const SLACK: i64 = 450_000;
const STILL: i64 = 1_000_000; // time without a new frame after which the picture counts as having stood still

/// Chooses the frame for each refresh.
struct Picker {
    interval: f64,
    /// Average time between source frames.
    period: f64,
    /// Average distance of shown frames from their ideal time. When it is off by most of a frame, one is skipped or held.
    centre: f64,
    last_time: i64,
    started: bool,
    skipped: u64,
    recentred: u64,
}

impl Picker {
    fn pick(&mut self, q: &mut VecDeque<Frame>, target: i64, spare: &mut Vec<Vec<u8>>) -> Option<Frame> {
        let limit = 0.75 * self.period.max(self.interval);
        if self.started && self.centre < -limit {
            self.centre += self.interval;
            self.recentred += 1;
            return None;
        }
        if self.started && self.centre > limit && q.len() > 1 {
            spare.push(q.pop_front().unwrap().data);
            self.centre -= self.period;
            self.recentred += 1;
        }
        // The first frame, also after the picture stood still, goes to the nearest refresh. The rest may be early or late by SLACK.
        let moving = self.started && q.front().is_some_and(|f| f.time - self.last_time < STILL);
        let early = if moving { SLACK } else { (self.interval / 2.0) as i64 };
        let mut chosen: Option<Frame> = None;
        while q.front().is_some_and(|f| f.time <= target + early) {
            let more_due = q.get(1).is_some_and(|f| f.time <= target - SLACK);
            if let Some(old) = chosen.replace(q.pop_front().unwrap()) {
                self.skipped += 1;
                spare.push(old.data);
            }
            if !more_due {
                break;
            }
        }
        if let Some(f) = &chosen {
            let gap = (f.time - self.last_time) as f64;
            let late = (target - f.time) as f64;
            if moving {
                self.period += 0.02 * (gap - self.period);
                self.centre += 0.02 * (late - self.centre);
            } else {
                self.centre = late;
            }
            self.last_time = f.time;
            self.started = true;
        }
        chosen
    }
}

/// Finds out when frames really reached the screen, from the display statistics.
struct Screen {
    interval: f64,
    freq: f64,
    predicted: VecDeque<(u32, f64)>,
    seen: u32,
    sum: f64,
    n: u32,
}

impl Screen {
    fn note(&mut self, sc: &IDXGISwapChain2, clock: f64) {
        unsafe {
            self.predicted.push_back((sc.GetLastPresentCount().unwrap_or(0), clock));
            if self.predicted.len() > 64 {
                self.predicted.pop_front();
            }
            let mut st = DXGI_FRAME_STATISTICS::default();
            if sc.GetFrameStatistics(&mut st).is_ok() && st.PresentCount != self.seen && st.SyncQPCTime != 0 {
                self.seen = st.PresentCount;
                let sync = st.SyncQPCTime as f64 * 1e7 / self.freq;
                let on_screen = sync - (st.SyncRefreshCount.wrapping_sub(st.PresentRefreshCount) as i32) as f64 * self.interval;
                if let Some((_, c)) = self.predicted.iter().find(|(id, _)| *id == st.PresentCount) {
                    self.sum += on_screen - c;
                    self.n += 1;
                }
            }
        }
    }
}

pub fn run(hwnd: HWND, queue: u32, sh: &Shared) -> Result<()> {
    let g = gpu::device()?;
    let size = (sh.width, sh.height);
    let (sc, wait) = gpu::swapchain(&g, hwnd, queue, size)?;
    let conv = gpu::Converter::new(&g, false, size, size)?;
    let nv12 = gpu::texture(&g, size.0, size.1, DXGI_FORMAT_NV12, D3D11_BIND_RENDER_TARGET, D3D11_USAGE_DEFAULT, 0)?;
    let input = conv.input(&nv12)?;
    let back: ID3D11Texture2D = unsafe { sc.GetBuffer(0)? };
    let output = conv.output(&back)?;
    let staging: Vec<_> = (0..queue + 2).map(|_| gpu::staging(&g, size.0, size.1, D3D11_CPU_ACCESS_WRITE)).collect::<Result<_>>()?;
    let mut black = vec![16u8; bytes(size.0, size.1)];
    black[(size.0 * size.1) as usize..].fill(128);
    upload(&g, &staging[0], &nv12, &black, sh)?;

    let mut freq = 1i64;
    unsafe { QueryPerformanceFrequency(&mut freq)? };
    let interval = gpu::refresh_interval(hwnd);
    let mut screen = Screen { interval, freq: freq as f64, predicted: VecDeque::new(), seen: 0, sum: 0.0, n: 0 };
    let mut picker = Picker { interval, period: interval, centre: 0.0, last_time: 0, started: false, skipped: 0, recentred: 0 };
    let mut test = Measure::default();
    let (mut shown, mut repeats, mut slot) = (0u64, 0u64, 0usize);
    let (mut late_sum, mut late_n, mut next_stat) = (0f64, 0u32, now() + 10_000_000);

    // Frames are finished up to `queue` refreshes early, so a busy GPU does not leave the screen without a new one.
    // `clock` is when the frame being prepared will appear: one refresh after the one before it.
    let lead = queue as f64 * interval;
    let (mut clock, mut ran_dry) = (now() as f64 + lead, 0u64);

    while !sh.stop.load(Relaxed) {
        unsafe { WaitForSingleObject(wait, 100) };
        clock += interval;
        let off = now() as f64 + lead - clock;
        if off.abs() > lead + interval / 2.0 {
            clock += off; // the queue ran empty (or start-up, or the copy was hidden): start again from the real time
            ran_dry += (shown > 0) as u64;
        } else {
            clock += off * 0.01; // follow the screen's true rate
        }
        let target = clock as i64 - sh.delay.load(Relaxed);
        let chosen = {
            let mut spare = Vec::new();
            let chosen = picker.pick(&mut sh.frames.lock().unwrap(), target, &mut spare);
            if !spare.is_empty() {
                sh.spare.lock().unwrap().append(&mut spare);
            }
            chosen
        };
        if let Some(f) = chosen {
            upload(&g, &staging[slot], &nv12, &f.data, sh)?;
            slot = (slot + 1) % staging.len();
            late_sum += clock - f.time as f64;
            late_n += 1;
            shown += 1;
            if sh.measure {
                test.note(&f, sh.width);
            }
            sh.spare.lock().unwrap().push(f.data);
            sh.showing.store(true, Relaxed);
        } else if shown > 0 {
            repeats += 1;
        }
        conv.convert(&input, &output)?;
        unsafe { sc.Present(1, DXGI_PRESENT(0)).ok()? };
        screen.note(&sc, clock);
        let t = now();
        if t > next_stat {
            let dark = sh.dark_since.load(Relaxed);
            println!(
                "STAT {{\"t\":{:.4},\"frames\":{late_n},\"picture_s\":{:.5},\"wanted_s\":{:.5},\"bias_ms\":{:.2},\"draw_ms\":{:.2},\"shown\":{shown},\
                 \"skipped\":{},\"repeats\":{repeats},\"dry\":{ran_dry},\"no_room\":{},\"lost\":{},\"buffers\":{},\"black_s\":{:.1}}}",
                clock / 1e7, late_sum / late_n.max(1) as f64 / 1e7, sh.delay.load(Relaxed) as f64 / 1e7, screen.sum / screen.n.max(1) as f64 / 1e4,
                test.take_draw(), picker.skipped, sh.no_room.load(Relaxed), test.lost, sh.buffers.load(Relaxed),
                if dark == 0 { 0.0 } else { (t - dark) as f64 / 1e7 },
            );
            (late_sum, late_n, screen.sum, screen.n, next_stat) = (0.0, 0, 0.0, 0, t + 10_000_000);
        }
    }
    if sh.measure {
        let total = test.last.saturating_sub(test.first) + 1;
        println!(
            "RESULT {{\"total\":{total},\"lost\":{},\"skipped\":{},\"never_captured\":{},\"twice\":{},\"recentred\":{},\"dry\":{ran_dry},\"megabytes\":{}}}",
            test.lost, picker.skipped, sh.never_captured.load(Relaxed), test.twice, picker.recentred,
            sh.buffers.load(Relaxed) * bytes(sh.width, sh.height) / 1_000_000,
        );
    }
    Ok(())
}

/// Test window only: its frames carry their draw time and number.
#[derive(Default)]
struct Measure {
    first: u64,
    last: u64,
    lost: u64,
    twice: u64,
    draw_sum: f64,
    draw_n: u32,
}

impl Measure {
    fn note(&mut self, f: &Frame, width: u32) {
        let (drawn, no) = (read_code(&f.data, width, 0) as i64, read_code(&f.data, width, 1));
        if drawn > 0 {
            self.draw_sum += (f.time - drawn) as f64;
            self.draw_n += 1;
        }
        if self.first == 0 {
            self.first = no;
        } else if no > self.last {
            self.lost += no - self.last - 1;
        }
        self.twice += (no == self.last) as u64;
        self.last = no;
    }

    /// Milliseconds from drawing to capture, on average since the last call.
    fn take_draw(&mut self) -> f64 {
        let v = self.draw_sum / self.draw_n.max(1) as f64 / 1e4;
        (self.draw_sum, self.draw_n) = (0.0, 0);
        v
    }
}

/// Copies a frame from memory to the GPU.
fn upload(g: &gpu::Gpu, staging: &ID3D11Texture2D, to: &ID3D11Texture2D, data: &[u8], sh: &Shared) -> Result<()> {
    let mut m = D3D11_MAPPED_SUBRESOURCE::default();
    let w = sh.width as usize;
    unsafe {
        g.ctx.Map(staging, 0, D3D11_MAP_WRITE, 0, Some(&mut m))?;
        for row in 0..(sh.height * 3 / 2) as usize {
            std::ptr::copy_nonoverlapping(data.as_ptr().add(row * w), (m.pData as *mut u8).add(row * m.RowPitch as usize), w);
        }
        g.ctx.Unmap(staging, 0);
        g.ctx.CopyResource(to, staging);
    }
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    const REFRESH: i64 = 166_667;

    /// Shows a source for some seconds; returns shown (screen time, frame time) and the picker.
    fn show(times: &[i64], seconds: i64) -> (Vec<(i64, i64)>, Picker) {
        let mut p =
            Picker { interval: REFRESH as f64, period: REFRESH as f64, centre: 0.0, last_time: 0, started: false, skipped: 0, recentred: 0 };
        let mut q: VecDeque<Frame> = times.iter().map(|t| Frame { time: *t, data: vec![] }).collect();
        let (mut out, mut spare) = (vec![], vec![]);
        for i in 0..seconds * 60 {
            if let Some(f) = p.pick(&mut q, i * REFRESH, &mut spare) {
                out.push((i * REFRESH, f.time));
            }
        }
        assert_eq!(out.len() + spare.len() + q.len(), times.len(), "every buffer comes back");
        (out, p)
    }

    #[test]
    fn steady_60_fps_loses_nothing() {
        let times: Vec<i64> = (0..600).map(|i| 1_000 + i * REFRESH).collect();
        let (out, p) = show(&times, 11);
        assert_eq!((out.len(), p.skipped, p.recentred), (600, 0, 0));
    }

    #[test]
    fn a_single_late_frame_is_not_skipped() {
        let times: Vec<i64> = (0..600).map(|i| 1_000 + i * REFRESH + if i % 60 == 30 { 140_000 } else { 0 }).collect();
        let (out, p) = show(&times, 11);
        assert_eq!((out.len(), p.skipped), (600, 0));
    }

    #[test]
    fn film_at_24_fps_stays_on_time() {
        let times: Vec<i64> = (0..240).map(|i| 1_000 + i * 416_667).collect();
        let (out, _) = show(&times, 11);
        assert_eq!(out.len(), 240);
        assert!(out.iter().all(|(at, t)| (at - t).abs() < 460_000));
    }

    #[test]
    fn standing_picture_then_movement_is_on_time() {
        let mut times: Vec<i64> = (0..60).map(|i| 1_000 + i * REFRESH).collect();
        times.extend((0..120).map(|i| 50_000_000 + i * REFRESH));
        let (out, p) = show(&times, 11);
        assert_eq!((out.len(), p.skipped), (180, 0));
        assert!(out.iter().all(|(at, t)| (at - t).abs() < 460_000));
    }

    #[test]
    fn faster_source_than_screen_stays_on_time() {
        let times: Vec<i64> = (0..750).map(|i| 1_000 + i * 133_333).collect();
        let (out, _) = show(&times, 10);
        assert!(out.iter().skip(1).all(|(at, t)| (at - t).abs() < 620_000), "{:?}", out.iter().map(|(a, t)| (a - t).abs()).max());
        assert!(out.len() > 560);
    }
}
