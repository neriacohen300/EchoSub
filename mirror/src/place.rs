//! Keeps the copy exactly over the original window: same place, same size, directly above it and below everything that covers it.

use windows::Win32::Foundation::{HWND, RECT};
use windows::Win32::Graphics::Dwm::{DwmGetWindowAttribute, DWMWA_EXTENDED_FRAME_BOUNDS};
use windows::Win32::UI::WindowsAndMessaging::*;

pub enum Follow {
    Over,
    Minimized,
    Gone,
}

/// The part of the window that is seen and captured, without its invisible border. None if the window is gone.
pub fn visible_area(target: HWND) -> Option<RECT> {
    let mut r = RECT::default();
    unsafe {
        if !IsWindow(Some(target)).as_bool() {
            return None;
        }
        DwmGetWindowAttribute(target, DWMWA_EXTENDED_FRAME_BOUNDS, &mut r as *mut _ as _, std::mem::size_of::<RECT>() as u32).ok()?;
    }
    Some(r)
}

pub fn follow(copy: HWND, target: HWND) -> Follow {
    unsafe {
        let Some(want) = visible_area(target) else { return Follow::Gone };
        let visible = IsWindowVisible(copy).as_bool();
        if IsIconic(target).as_bool() || !IsWindowVisible(target).as_bool() {
            if visible {
                let _ = ShowWindow(copy, SW_HIDE);
            }
            return Follow::Minimized;
        }
        let mut is = RECT::default();
        let _ = GetWindowRect(copy, &mut is);
        let above = GetWindow(target, GW_HWNDPREV).ok();
        let ours = above == Some(copy);
        if visible && ours && is == want {
            return Follow::Over;
        }
        let on_top = GetWindowLongW(target, GWL_EXSTYLE) as u32 & WS_EX_TOPMOST.0 != 0;
        let after = match above {
            Some(w) if w != copy => w,
            _ if on_top => HWND_TOPMOST,
            _ => HWND_TOP,
        };
        let mut flags = SWP_NOACTIVATE | SWP_SHOWWINDOW | SWP_NOOWNERZORDER;
        if ours {
            flags |= SWP_NOZORDER;
        }
        let _ = SetWindowPos(copy, Some(after), want.left, want.top, want.right - want.left, want.bottom - want.top, flags);
        Follow::Over
    }
}
