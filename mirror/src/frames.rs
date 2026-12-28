//! Frames kept in normal memory, uncompressed as NV12, between the capture and the present thread.

use std::collections::VecDeque;
use std::sync::atomic::{AtomicBool, AtomicI64, AtomicU64, AtomicUsize};
use std::sync::Mutex;
use windows::Win32::System::SystemInformation::{GlobalMemoryStatusEx, MEMORYSTATUSEX};

const LARGEST: (f64, f64) = (1920.0, 1080.0); // larger windows are stored smaller; 4K would take 7.5 GB for 10 s
const SMALLEST_WIDTH: f64 = 480.0;
const MOST_FPS: f64 = 76.0;
const LEAVE_FREE: f64 = 2e9; // bytes left to everything else on the PC

pub struct Frame {
    pub time: i64,
    pub data: Vec<u8>,
}

pub struct Shared {
    pub width: u32,
    pub height: u32,
    pub most: usize, // frames
    pub measure: bool,
    pub frames: Mutex<VecDeque<Frame>>,
    pub spare: Mutex<Vec<Vec<u8>>>,
    pub buffers: AtomicUsize,
    pub delay: AtomicI64, // 100 ns; follows the sound
    pub stop: AtomicBool,
    pub showing: AtomicBool,
    pub captured: AtomicU64,
    pub no_room: AtomicU64,       // frames left out because the memory allowed was full
    pub dark_since: AtomicI64,    // 0 while the picture is not black
    pub never_captured: AtomicU64, // test window frames that Windows did not deliver
}

impl Shared {
    pub fn new(width: u32, height: u32, most: usize, delay: f64, measure: bool) -> Self {
        Self {
            width,
            height,
            most,
            measure,
            frames: Default::default(),
            spare: Default::default(),
            buffers: Default::default(),
            delay: AtomicI64::new((delay * 1e7) as i64),
            stop: Default::default(),
            showing: Default::default(),
            captured: Default::default(),
            no_room: Default::default(),
            dark_since: Default::default(),
            never_captured: Default::default(),
        }
    }
}

pub fn bytes(width: u32, height: u32) -> usize {
    (width * height * 3 / 2) as usize
}

/// Size of the stored pictures and how many of them may be kept, so that `delay` seconds fit in memory.
pub fn plan(width: i32, height: i32, delay: f64, max_mb: Option<f64>) -> Option<(u32, u32, usize)> {
    if width < 16 || height < 16 {
        return None;
    }
    let mut m = MEMORYSTATUSEX { dwLength: std::mem::size_of::<MEMORYSTATUSEX>() as u32, ..Default::default() };
    unsafe { GlobalMemoryStatusEx(&mut m).ok()? };
    let room = max_mb.map_or(m.ullAvailPhys as f64 - LEAVE_FREE, |v| v * 1e6);
    let (w, h) = (width as f64, height as f64);
    let count = ((delay + 1.0) * MOST_FPS).ceil();
    let mut scale = (LARGEST.0 / w).min(LARGEST.1 / h).min(1.0);
    let need = w * scale * h * scale * 1.5 * count;
    if need > room {
        scale *= (room.max(0.0) / need).sqrt();
        if w * scale < SMALLEST_WIDTH.min(w) {
            return None;
        }
    }
    let even = |v: f64| ((v * scale / 2.0).round() as u32 * 2).max(2);
    Some((even(w), even(h), count as usize))
}

pub const BLOCK: usize = 16;

/// Test window only: reads a number from a row of black and white blocks at the top of the picture.
pub fn read_code(data: &[u8], width: u32, row: usize) -> u64 {
    if width < (64 * BLOCK) as u32 {
        return 0;
    }
    let y = (row * BLOCK + BLOCK / 2) * width as usize;
    (0..64).fold(0, |v, bit| v | ((data[y + bit * BLOCK + BLOCK / 2] > 128) as u64) << bit)
}

/// True if the brightness part of the picture is all black. Looks at a grid of about a thousand points.
pub fn is_black(data: &[u8], width: u32, height: u32) -> bool {
    let (w, h) = (width as usize, height as usize);
    (0..24).all(|i| (0..40).all(|j| data[(h * (2 * i + 1) / 48) * w + w * (2 * j + 1) / 80] <= 20))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ten_seconds_of_full_hd_need_about_2600_mb() {
        let (w, h, n) = plan(1920, 1080, 10.0, Some(4000.0)).unwrap();
        assert_eq!((w, h, n * bytes(w, h) / 1_000_000), (1920, 1080, 2600));
    }

    #[test]
    fn large_windows_and_little_memory_make_pictures_smaller() {
        assert_eq!(plan(3840, 2160, 10.0, Some(9000.0)).map(|p| (p.0, p.1)), Some((1920, 1080)));
        let (w, h, n) = plan(1920, 1080, 10.0, Some(1000.0)).unwrap();
        assert!(w < 1920 && w > 1000 && n * bytes(w, h) <= 1_010_000_000);
        assert!((w as f64 / h as f64 - 16.0 / 9.0).abs() < 0.01);
        assert!(w % 2 == 0 && h % 2 == 0);
        assert_eq!(plan(1920, 1080, 10.0, Some(50.0)), None);
        assert_eq!(plan(1920, 1080, 10.0, Some(-5.0)), None);
        assert_eq!(plan(0, 0, 10.0, Some(5000.0)), None);
    }

    #[test]
    fn black_pictures_are_recognised() {
        let mut data = vec![16u8; bytes(640, 360)];
        assert!(is_black(&data, 640, 360));
        data[..640 * 180].fill(90);
        assert!(!is_black(&data, 640, 360));
    }
}
