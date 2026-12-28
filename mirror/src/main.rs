//! Shows a delayed copy of one window exactly over that window. EchoSub starts it, one process per session.
//!
//! echosub_mirror --hwnd N --delay SECONDS [--max-mb N] [--queue 4] [--measure]
//!
//! Standard input:   "delay SECONDS" to follow the sound. The program ends when the input closes.
//! Standard output:  STATE filling | showing | minimized | closed
//!                   SIZE width height megabytes      size of the stored pictures and the most memory they may take
//!                   STAT {json}                      once a second
//!                   ERROR text                       then the program ends
//!                   RESULT {json}                    at the end, with --measure (test window only)
//!
//! Frames are held in memory only. Mouse and keyboard go to the original window; what they do is seen after the delay.

mod capture;
mod frames;
mod gpu;
mod place;
mod present;

use frames::Shared;
use std::collections::HashMap;
use std::sync::atomic::Ordering::Relaxed;
use std::sync::Arc;
use windows::core::Result;
use windows::Win32::Foundation::HWND;
use windows::Win32::System::Performance::{QueryPerformanceCounter, QueryPerformanceFrequency};
use windows::Win32::System::WinRT::{RoInitialize, RO_INIT_MULTITHREADED};
use windows::Win32::UI::HiDpi::{SetProcessDpiAwarenessContext, DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2};

/// Windows performance counter in 100 ns units: the clock of window capture, and of Python's perf_counter.
pub fn now() -> i64 {
    let (mut c, mut f) = (0, 0);
    unsafe {
        let _ = QueryPerformanceCounter(&mut c);
        let _ = QueryPerformanceFrequency(&mut f);
    }
    (c as i128 * 10_000_000 / f as i128) as i64
}

fn arguments() -> HashMap<String, f64> {
    let mut map = HashMap::new();
    let mut key: Option<String> = None;
    for a in std::env::args().skip(1) {
        if let Some(k) = a.strip_prefix("--") {
            map.insert(k.to_string(), 1.0);
            key = Some(k.to_string());
        } else if let (Some(k), Ok(v)) = (key.take(), a.parse()) {
            map.insert(k, v);
        }
    }
    map
}

fn main() {
    if let Err(e) = run() {
        println!("ERROR {}", e.message().replace(['\r', '\n'], " "));
        std::process::exit(1);
    }
}

fn run() -> Result<()> {
    unsafe {
        SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2)?;
        RoInitialize(RO_INIT_MULTITHREADED)?;
    }
    let args = arguments();
    let get = |k: &str, d: f64| args.get(k).copied().unwrap_or(d);
    let target = HWND(get("hwnd", 0.0) as isize as _);
    let delay = get("delay", 10.0);
    let Some(area) = place::visible_area(target) else {
        println!("ERROR the window is gone");
        std::process::exit(1);
    };
    let plan = frames::plan(area.right - area.left, area.bottom - area.top, delay, args.get("max-mb").copied());
    let Some((width, height, most)) = plan else {
        println!("ERROR not enough free memory for {delay} seconds of this window");
        std::process::exit(1);
    };
    println!("SIZE {width} {height} {}", most * frames::bytes(width, height) / 1_000_000);

    let copy = gpu::window(area)?;
    let shared = Arc::new(Shared::new(width, height, most, delay, args.contains_key("measure")));
    let s = shared.clone();
    std::thread::spawn(move || {
        for line in std::io::stdin().lines().map_while(std::result::Result::ok) {
            if let Some(d) = line.strip_prefix("delay ").and_then(|v| v.trim().parse::<f64>().ok()) {
                s.delay.store((d * 1e7) as i64, Relaxed);
            }
        }
        s.stop.store(true, Relaxed);
    });
    let queue = get("queue", 4.0) as u32;
    let (s1, s2) = (shared.clone(), shared.clone());
    let (t, c) = (target.0 as isize, copy.0 as isize);
    let capture = std::thread::spawn(move || capture::run(HWND(t as _), &s1));
    let present = std::thread::spawn(move || present::run(HWND(c as _), queue, &s2));

    let mut state = "";
    while !shared.stop.load(Relaxed) && !capture.is_finished() && !present.is_finished() && gpu::pump(8) {
        let new = match place::follow(copy, target) {
            place::Follow::Gone => "closed",
            place::Follow::Minimized => "minimized",
            place::Follow::Over if shared.showing.load(Relaxed) => "showing",
            place::Follow::Over => "filling",
        };
        if new != state {
            state = new;
            println!("STATE {state}");
        }
        if state == "closed" {
            break;
        }
    }
    shared.stop.store(true, Relaxed);
    capture.join().expect("capture thread")?;
    present.join().expect("present thread")
}
