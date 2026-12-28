//! Direct3D helpers: device, window, swap chain, colour conversion.

use std::mem::ManuallyDrop;
use windows::core::{w, Interface, Result, PCWSTR};
use windows::Win32::Foundation::{COLORREF, HANDLE, HMODULE, HWND, LPARAM, LRESULT, RECT, WPARAM};
use windows::Win32::Graphics::Direct3D::D3D_DRIVER_TYPE_HARDWARE;
use windows::Win32::Graphics::Direct3D11::*;
use windows::Win32::Graphics::Dxgi::Common::*;
use windows::Win32::Graphics::Dxgi::*;
use windows::Win32::Graphics::Gdi::*;
use windows::Win32::System::LibraryLoader::GetModuleHandleW;
use windows::Win32::UI::WindowsAndMessaging::*;

pub struct Gpu {
    pub device: ID3D11Device,
    pub ctx: ID3D11DeviceContext,
}

pub fn device() -> Result<Gpu> {
    let (mut device, mut ctx) = (None, None);
    unsafe {
        D3D11CreateDevice(
            None,
            D3D_DRIVER_TYPE_HARDWARE,
            HMODULE::default(),
            D3D11_CREATE_DEVICE_BGRA_SUPPORT | D3D11_CREATE_DEVICE_VIDEO_SUPPORT,
            None,
            D3D11_SDK_VERSION,
            Some(&mut device),
            None,
            Some(&mut ctx),
        )?;
        let device: ID3D11Device = device.unwrap();
        // Ask to go ahead of compute work such as Whisper.
        let _ = device.cast::<IDXGIDevice>()?.SetGPUThreadPriority(7);
        Ok(Gpu { device, ctx: ctx.unwrap() })
    }
}

/// A picture the CPU can read or write.
pub fn staging(g: &Gpu, w: u32, h: u32, access: D3D11_CPU_ACCESS_FLAG) -> Result<ID3D11Texture2D> {
    texture(g, w, h, DXGI_FORMAT_NV12, D3D11_BIND_FLAG(0), D3D11_USAGE_STAGING, access.0 as u32)
}

pub fn texture(g: &Gpu, w: u32, h: u32, format: DXGI_FORMAT, bind: D3D11_BIND_FLAG, usage: D3D11_USAGE, cpu: u32) -> Result<ID3D11Texture2D> {
    let desc = D3D11_TEXTURE2D_DESC {
        Width: w,
        Height: h,
        MipLevels: 1,
        ArraySize: 1,
        Format: format,
        SampleDesc: DXGI_SAMPLE_DESC { Count: 1, Quality: 0 },
        Usage: usage,
        BindFlags: bind.0 as u32,
        CPUAccessFlags: cpu,
        MiscFlags: 0,
    };
    let mut t = None;
    unsafe { g.device.CreateTexture2D(&desc, None, Some(&mut t))? };
    Ok(t.unwrap())
}

extern "system" fn wndproc(hwnd: HWND, msg: u32, wp: WPARAM, lp: LPARAM) -> LRESULT {
    unsafe {
        if msg == WM_DESTROY {
            PostQuitMessage(0);
            return LRESULT(0);
        }
        DefWindowProcW(hwnd, msg, wp, lp)
    }
}

/// The window of the copy. It never takes the focus, has no taskbar button, and mouse clicks go through it.
pub fn window(at: RECT) -> Result<HWND> {
    unsafe {
        let instance = GetModuleHandleW(None)?;
        let class = w!("EchoSubMirror");
        let wc = WNDCLASSW {
            lpfnWndProc: Some(wndproc),
            hInstance: instance.into(),
            lpszClassName: class,
            hCursor: LoadCursorW(None, IDC_ARROW)?,
            ..Default::default()
        };
        RegisterClassW(&wc);
        let ex = WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_TRANSPARENT;
        let (w, h) = (at.right - at.left, at.bottom - at.top);
        let hwnd = CreateWindowExW(ex, class, w!("EchoSub delayed copy"), WS_POPUP, at.left, at.top, w, h, None, None, Some(instance.into()), None)?;
        SetLayeredWindowAttributes(hwnd, COLORREF(0), 255, LWA_ALPHA)?;
        Ok(hwnd)
    }
}

/// Handles window messages for up to `ms`. Returns false once the window is closed.
pub fn pump(ms: u32) -> bool {
    unsafe {
        MsgWaitForMultipleObjects(None, false, ms, QS_ALLINPUT);
        let mut m = MSG::default();
        while PeekMessageW(&mut m, None, 0, 0, PM_REMOVE).as_bool() {
            if m.message == WM_QUIT {
                return false;
            }
            DispatchMessageW(&m);
        }
    }
    true
}

/// Vsynced swap chain plus the handle that signals when the next frame may be drawn.
/// `queue` is how many finished frames may wait for their turn on screen.
pub fn swapchain(g: &Gpu, hwnd: HWND, queue: u32, size: (u32, u32)) -> Result<(IDXGISwapChain2, HANDLE)> {
    unsafe {
        let factory: IDXGIFactory2 = g.device.cast::<IDXGIDevice>()?.GetAdapter()?.GetParent()?;
        let desc = DXGI_SWAP_CHAIN_DESC1 {
            Width: size.0,
            Height: size.1,
            Scaling: DXGI_SCALING_STRETCH, // the window may change size; Windows then stretches the picture
            Format: DXGI_FORMAT_B8G8R8A8_UNORM,
            SampleDesc: DXGI_SAMPLE_DESC { Count: 1, Quality: 0 },
            BufferUsage: DXGI_USAGE_RENDER_TARGET_OUTPUT,
            BufferCount: queue + 2,
            SwapEffect: DXGI_SWAP_EFFECT_FLIP_DISCARD,
            Flags: DXGI_SWAP_CHAIN_FLAG_FRAME_LATENCY_WAITABLE_OBJECT.0 as u32,
            ..Default::default()
        };
        let sc: IDXGISwapChain2 = factory.CreateSwapChainForHwnd(&g.device, hwnd, &desc, None, None)?.cast()?;
        sc.SetMaximumFrameLatency(queue)?;
        let wait = sc.GetFrameLatencyWaitableObject();
        Ok((sc, wait))
    }
}

/// Refresh time of the screen the window is on, in 100 ns units.
pub fn refresh_interval(hwnd: HWND) -> f64 {
    unsafe {
        let mut info = MONITORINFOEXW::default();
        info.monitorInfo.cbSize = std::mem::size_of::<MONITORINFOEXW>() as u32;
        let _ = GetMonitorInfoW(MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST), &mut info as *mut _ as *mut MONITORINFO);
        let mut mode = DEVMODEW { dmSize: std::mem::size_of::<DEVMODEW>() as u16, ..Default::default() };
        let _ = EnumDisplaySettingsW(PCWSTR(info.szDevice.as_ptr()), ENUM_CURRENT_SETTINGS, &mut mode);
        1e7 / mode.dmDisplayFrequency.max(30) as f64
    }
}

/// GPU colour conversion between BGRA and NV12 (BT.709), and scaling. Keeps the shape of the picture and fills the rest with black.
pub struct Converter {
    video: ID3D11VideoDevice,
    ctx: ID3D11VideoContext,
    list: ID3D11VideoProcessorEnumerator,
    vp: ID3D11VideoProcessor,
}

impl Converter {
    pub fn new(g: &Gpu, to_nv12: bool, from: (u32, u32), to: (u32, u32)) -> Result<Self> {
        unsafe {
            let video: ID3D11VideoDevice = g.device.cast()?;
            let ctx: ID3D11VideoContext = g.ctx.cast()?;
            let rate = DXGI_RATIONAL { Numerator: 60, Denominator: 1 };
            let list = video.CreateVideoProcessorEnumerator(&D3D11_VIDEO_PROCESSOR_CONTENT_DESC {
                InputFrameFormat: D3D11_VIDEO_FRAME_FORMAT_PROGRESSIVE,
                InputFrameRate: rate,
                InputWidth: from.0,
                InputHeight: from.1,
                OutputFrameRate: rate,
                OutputWidth: to.0,
                OutputHeight: to.1,
                Usage: D3D11_VIDEO_USAGE_OPTIMAL_SPEED,
            })?;
            let vp = video.CreateVideoProcessor(&list, 0)?;
            ctx.VideoProcessorSetStreamAutoProcessingMode(&vp, 0, false);
            // Bit 2: BT.709. Bits 4-5 = 1: 16-235 video range. All zero: full-range RGB.
            let rgb = D3D11_VIDEO_PROCESSOR_COLOR_SPACE { _bitfield: 0 };
            let yuv = D3D11_VIDEO_PROCESSOR_COLOR_SPACE { _bitfield: 0b01_0100 };
            let (i, o) = if to_nv12 { (rgb, yuv) } else { (yuv, rgb) };
            ctx.VideoProcessorSetStreamColorSpace(&vp, 0, &i);
            ctx.VideoProcessorSetOutputColorSpace(&vp, &o);
            let black = if to_nv12 {
                D3D11_VIDEO_COLOR_0 { YCbCr: D3D11_VIDEO_COLOR_YCbCrA { Y: 16.0 / 255.0, Cb: 0.5, Cr: 0.5, A: 1.0 } }
            } else {
                D3D11_VIDEO_COLOR_0 { RGBA: D3D11_VIDEO_COLOR_RGBA { R: 0.0, G: 0.0, B: 0.0, A: 1.0 } }
            };
            ctx.VideoProcessorSetOutputBackgroundColor(&vp, to_nv12, &D3D11_VIDEO_COLOR { Anonymous: black });
            let place = fit(from, to);
            ctx.VideoProcessorSetStreamDestRect(&vp, 0, true, Some(&place));
            Ok(Self { video, ctx, list, vp })
        }
    }

    pub fn output(&self, t: &ID3D11Texture2D) -> Result<ID3D11VideoProcessorOutputView> {
        let desc = D3D11_VIDEO_PROCESSOR_OUTPUT_VIEW_DESC {
            ViewDimension: D3D11_VPOV_DIMENSION_TEXTURE2D,
            ..Default::default()
        };
        let mut v = None;
        unsafe { self.video.CreateVideoProcessorOutputView(t, &self.list, &desc, Some(&mut v))? };
        Ok(v.unwrap())
    }

    pub fn input(&self, t: &ID3D11Texture2D) -> Result<ID3D11VideoProcessorInputView> {
        let desc = D3D11_VIDEO_PROCESSOR_INPUT_VIEW_DESC {
            ViewDimension: D3D11_VPIV_DIMENSION_TEXTURE2D,
            ..Default::default()
        };
        let mut v = None;
        unsafe { self.video.CreateVideoProcessorInputView(t, &self.list, &desc, Some(&mut v))? };
        Ok(v.unwrap())
    }

    pub fn convert(&self, from: &ID3D11VideoProcessorInputView, to: &ID3D11VideoProcessorOutputView) -> Result<()> {
        let mut s = [D3D11_VIDEO_PROCESSOR_STREAM {
            Enable: true.into(),
            pInputSurface: ManuallyDrop::new(Some(from.clone())),
            ..Default::default()
        }];
        let r = unsafe { self.ctx.VideoProcessorBlt(&self.vp, to, 0, &s) };
        unsafe { ManuallyDrop::drop(&mut s[0].pInputSurface) };
        r
    }
}

/// Where a picture of size `from` goes inside `to`, centred, with its shape kept. Differences of a few pixels are stretched away.
fn fit(from: (u32, u32), to: (u32, u32)) -> RECT {
    let (fw, fh, tw, th) = (from.0 as f64, from.1 as f64, to.0 as f64, to.1 as f64);
    let scale = (tw / fw).min(th / fh);
    let side = |size: f64, room: f64| {
        let v = size * scale;
        if room - v < 4.0 { (0, room as i32) } else { (((room - v) / 4.0) as i32 * 2, 0) }
    };
    let ((x, full_w), (y, full_h)) = (side(fw, tw), side(fh, th));
    RECT {
        left: x,
        top: y,
        right: if full_w > 0 { full_w } else { to.0 as i32 - x },
        bottom: if full_h > 0 { full_h } else { to.1 as i32 - y },
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn pictures_keep_their_shape() {
        let r = |f, t| { let r = fit(f, t); (r.left, r.top, r.right, r.bottom) };
        assert_eq!(r((1920, 1080), (1920, 1080)), (0, 0, 1920, 1080));
        assert_eq!(r((1601, 901), (1600, 900)), (0, 0, 1600, 900));
        assert_eq!(r((1000, 1000), (1920, 1080)), (420, 0, 1500, 1080));
        assert_eq!(r((2000, 500), (1000, 1000)), (0, 374, 1000, 626));
    }
}
