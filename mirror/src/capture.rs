//! Captures the window and puts its frames into memory.

use crate::frames::{bytes, is_black, read_code, Frame, Shared};
use crate::{gpu, now};
use std::collections::VecDeque;
use std::sync::atomic::Ordering::Relaxed;
use windows::core::{factory, Interface, Result};
use windows::Foundation::{TimeSpan, TypedEventHandler};
use windows::Graphics::Capture::*;
use windows::Graphics::DirectX::Direct3D11::IDirect3DDevice;
use windows::Graphics::DirectX::DirectXPixelFormat;
use windows::Graphics::SizeInt32;
use windows::Win32::Foundation::{HANDLE, HWND};
use windows::Win32::Graphics::Direct3D11::*;
use windows::Win32::Graphics::Dxgi::Common::{DXGI_FORMAT_B8G8R8A8_UNORM, DXGI_FORMAT_NV12};
use windows::Win32::Graphics::Dxgi::IDXGIDevice;
use windows::Win32::System::Threading::{CreateEventW, SetEvent, WaitForSingleObject};
use windows::Win32::System::WinRT::Direct3D11::{CreateDirect3D11DeviceFromDXGIDevice, IDirect3DDxgiInterfaceAccess};
use windows::Win32::System::WinRT::Graphics::Capture::IGraphicsCaptureItemInterop;
use windows::Win32::System::WinRT::{RoInitialize, RO_INIT_MULTITHREADED};

const TOO_SOON: i64 = 110_000; // 11 ms; faster screens would fill the memory and nothing would look better
const SLOTS: usize = 6;

/// Turns window pictures of one size into stored ones. Made anew when the window changes size.
struct Stage {
    size: SizeInt32,
    bgra: ID3D11Texture2D,
    conv: gpu::Converter,
    input: ID3D11VideoProcessorInputView,
    output: ID3D11VideoProcessorOutputView,
}

impl Stage {
    fn new(g: &gpu::Gpu, size: SizeInt32, sh: &Shared, nv12: &ID3D11Texture2D) -> Result<Self> {
        let (w, h) = (size.Width.max(1) as u32, size.Height.max(1) as u32);
        let bind = D3D11_BIND_RENDER_TARGET | D3D11_BIND_SHADER_RESOURCE;
        let bgra = gpu::texture(g, w, h, DXGI_FORMAT_B8G8R8A8_UNORM, bind, D3D11_USAGE_DEFAULT, 0)?;
        let conv = gpu::Converter::new(g, true, (w, h), (sh.width, sh.height))?;
        let (input, output) = (conv.input(&bgra)?, conv.output(nv12)?);
        Ok(Self { size, bgra, conv, input, output })
    }
}

pub fn run(target: HWND, sh: &Shared) -> Result<()> {
    unsafe {
        let _ = RoInitialize(RO_INIT_MULTITHREADED);
        let g = gpu::device()?;
        let rt: IDirect3DDevice = CreateDirect3D11DeviceFromDXGIDevice(&g.device.cast::<IDXGIDevice>()?)?.cast()?;
        let item: GraphicsCaptureItem = factory::<GraphicsCaptureItem, IGraphicsCaptureItemInterop>()?.CreateForWindow(target)?;
        let format = DirectXPixelFormat::B8G8R8A8UIntNormalized;
        let mut size = item.Size()?;
        let pool = Direct3D11CaptureFramePool::CreateFreeThreaded(&rt, format, 4, size)?;
        let event = CreateEventW(None, false, false, None)?;
        let raw = event.0 as isize;
        pool.FrameArrived(&TypedEventHandler::new(move |_, _| SetEvent(HANDLE(raw as _))))?;
        let session = pool.CreateCaptureSession(&item)?;
        session.SetIsCursorCaptureEnabled(false)?;
        let _ = session.SetIsBorderRequired(false);
        let _ = session.SetMinUpdateInterval(TimeSpan { Duration: 10_000 });
        session.StartCapture()?;

        let nv12 = gpu::texture(&g, sh.width, sh.height, DXGI_FORMAT_NV12, D3D11_BIND_RENDER_TARGET, D3D11_USAGE_DEFAULT, 0)?;
        let staging: Vec<_> = (0..SLOTS)
            .map(|_| gpu::staging(&g, sh.width, sh.height, D3D11_CPU_ACCESS_READ))
            .collect::<Result<_>>()?;
        let mut stage = Stage::new(&g, size, sh, &nv12)?;
        let mut waiting: VecDeque<(usize, i64)> = VecDeque::new();
        let (mut slot, mut last, mut last_no) = (0, 0i64, 0u64);

        while !sh.stop.load(Relaxed) {
            WaitForSingleObject(event, if waiting.is_empty() { 50 } else { 2 });
            while let Ok(frame) = pool.TryGetNextFrame() {
                let time = frame.SystemRelativeTime()?.Duration;
                let content = frame.ContentSize()?;
                if time - last >= TOO_SOON {
                    last = time;
                    if stage.size != size {
                        stage = Stage::new(&g, size, sh, &nv12)?;
                    }
                    let tex: ID3D11Texture2D = frame.Surface()?.cast::<IDirect3DDxgiInterfaceAccess>()?.GetInterface()?;
                    g.ctx.CopyResource(&stage.bgra, &tex);
                    stage.conv.convert(&stage.input, &stage.output)?;
                    if waiting.len() == staging.len() {
                        store(&g, &staging, &mut waiting, sh, true, &mut last_no)?;
                    }
                    g.ctx.CopyResource(&staging[slot], &nv12);
                    g.ctx.Flush();
                    waiting.push_back((slot, time));
                    slot = (slot + 1) % staging.len();
                    sh.captured.fetch_add(1, Relaxed);
                }
                let _ = frame.Close();
                if content != size && content.Width > 0 && content.Height > 0 {
                    size = content; // frames still have the old size until the pool is made anew
                    pool.Recreate(&rt, format, 4, size)?;
                }
            }
            while !waiting.is_empty() && store(&g, &staging, &mut waiting, sh, false, &mut last_no)? {}
        }
        let _ = session.Close();
        let _ = pool.Close();
        Ok(())
    }
}

/// Copies the oldest finished frame from the GPU into memory. False if the GPU is not done with it yet.
fn store(
    g: &gpu::Gpu, staging: &[ID3D11Texture2D], waiting: &mut VecDeque<(usize, i64)>, sh: &Shared, block: bool, last_no: &mut u64,
) -> Result<bool> {
    let (slot, time) = waiting[0];
    let mut m = D3D11_MAPPED_SUBRESOURCE::default();
    let flags = if block { 0 } else { D3D11_MAP_FLAG_DO_NOT_WAIT.0 as u32 };
    if let Err(e) = unsafe { g.ctx.Map(&staging[slot], 0, D3D11_MAP_READ, flags, Some(&mut m)) } {
        const STILL_DRAWING: i32 = 0x887A000Au32 as i32;
        return if e.code().0 == STILL_DRAWING { Ok(false) } else { Err(e) };
    }
    waiting.pop_front();
    let spare = sh.spare.lock().unwrap().pop();
    let buffer = spare.or_else(|| {
        (sh.buffers.load(Relaxed) < sh.most).then(|| {
            sh.buffers.fetch_add(1, Relaxed);
            vec![0; bytes(sh.width, sh.height)]
        })
    });
    let Some(mut data) = buffer else {
        unsafe { g.ctx.Unmap(&staging[slot], 0) };
        sh.no_room.fetch_add(1, Relaxed);
        return Ok(true);
    };
    let (w, pitch) = (sh.width as usize, m.RowPitch as usize);
    for row in 0..(sh.height * 3 / 2) as usize {
        unsafe { std::ptr::copy_nonoverlapping((m.pData as *const u8).add(row * pitch), data.as_mut_ptr().add(row * w), w) };
    }
    unsafe { g.ctx.Unmap(&staging[slot], 0) };
    if is_black(&data, sh.width, sh.height) {
        let _ = sh.dark_since.compare_exchange(0, now(), Relaxed, Relaxed);
    } else {
        sh.dark_since.store(0, Relaxed);
    }
    if sh.measure {
        let no = read_code(&data, sh.width, 1);
        if *last_no != 0 && no > *last_no && no - *last_no < 1000 {
            sh.never_captured.fetch_add(no - *last_no - 1, Relaxed);
        }
        *last_no = no;
    }
    sh.frames.lock().unwrap().push_back(Frame { time, data });
    Ok(true)
}
