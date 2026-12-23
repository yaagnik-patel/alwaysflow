"""Windows click-through visual arrow & touch-ripple overlay (UpdateLayeredWindow)."""

from __future__ import annotations

import ctypes
import math
import queue
import threading
import time
from ctypes import wintypes

from PIL import Image, ImageDraw, ImageFont

from ._win32 import ensure_dpi_aware

WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000

SW_HIDE = 0
SW_SHOWNOACTIVATE = 4

HWND_TOPMOST = -1
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
SWP_NOZORDER = 0x0004

ULW_ALPHA = 0x00000002
AC_SRC_OVER = 0x00
AC_SRC_ALPHA = 0x01

DIB_RGB_COLORS = 0
BI_RGB = 0

PM_REMOVE = 0x0001
WM_QUIT = 0x0012

WIN_W = 280
WIN_H = 120
HOTSPOT_X = 36
HOTSPOT_Y = 36
SUPERSAMPLE = 2

IDLE_HIDE_S = 2.8
RIPPLE_DURATION_S = 0.65

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HCURSOR),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


class POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class SIZE(ctypes.Structure):
    _fields_ = [("cx", wintypes.LONG), ("cy", wintypes.LONG)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


def _premultiplied_bgra(img: Image.Image) -> bytes:
    """Convert RGBA PIL image into top-down premultiplied BGRA bytes for UpdateLayeredWindow."""
    rgba = img.convert("RGBA")
    r, g, b, a = rgba.split()
    # Premultiply RGB by alpha channel via lookup tables (fast, pure Pillow)
    r_bytes = r.tobytes()
    g_bytes = g.tobytes()
    b_bytes = b.tobytes()
    a_bytes = a.tobytes()
    out = bytearray(len(a_bytes) * 4)
    for i, alpha in enumerate(a_bytes):
        j = i * 4
        if alpha == 0:
            continue
        if alpha == 255:
            out[j] = b_bytes[i]
            out[j + 1] = g_bytes[i]
            out[j + 2] = r_bytes[i]
            out[j + 3] = 255
        else:
            out[j] = (b_bytes[i] * alpha) // 255
            out[j + 1] = (g_bytes[i] * alpha) // 255
            out[j + 2] = (r_bytes[i] * alpha) // 255
            out[j + 3] = alpha
    return bytes(out)


def _load_font(size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for name in ("segoeui.ttf", "arial.ttf"):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def render_arrow_frame(
    label: str = "",
    ripple_progress: float | None = None,
    pressed: bool = False,
    opacity: float = 1.0,
) -> Image.Image:
    """Render the anti-aliased Windows-style AlwaysFlow touch arrow + ripple + badge."""
    s = SUPERSAMPLE
    w, h = WIN_W * s, WIN_H * s
    hx, hy = HOTSPOT_X * s, HOTSPOT_Y * s
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # 1. Expanding touch ripple centered right under the arrow tip
    if ripple_progress is not None and 0.0 <= ripple_progress <= 1.0:
        k = ripple_progress
        rad = int((6 + 24 * k) * s)
        alpha_outer = max(0, min(255, int(220 * (1.0 - k) * opacity)))
        alpha_fill = max(0, min(255, int(55 * (1.0 - k) * opacity)))
        if alpha_outer > 0:
            draw.ellipse(
                (hx - rad, hy - rad, hx + rad, hy + rad),
                fill=(34, 197, 94, alpha_fill),
                outline=(34, 197, 94, alpha_outer),
                width=int(2.5 * s),
            )
            inner_rad = max(3 * s, int((3 + 12 * k) * s))
            draw.ellipse(
                (hx - inner_rad, hy - inner_rad, hx + inner_rad, hy + inner_rad),
                outline=(134, 239, 172, max(0, int(180 * (1.0 - k) * opacity))),
                width=int(1.5 * s),
            )

    # 2. Classic Windows cursor arrow polygon anchored at (hx, hy)
    scale = 0.92 if pressed else 1.0
    arrow_pts = [
        (0, 0),
        (0, 26),
        (6, 20),
        (11, 31),
        (15, 29),
        (10, 18),
        (18, 18),
    ]
    pts = [(hx + px * s * scale, hy + py * s * scale) for px, py in arrow_pts]

    # Soft shadow under the arrow
    shadow_pts = [(x + 1.5 * s, y + 2.0 * s) for x, y in pts]
    draw.polygon(shadow_pts, fill=(15, 23, 42, int(95 * opacity)))

    # Crisp dark border + emerald outer accent + white Windows arrow fill
    a_val = int(255 * opacity)
    draw.polygon(pts, fill=(255, 255, 255, a_val), outline=(15, 23, 42, a_val), width=int(2.0 * s))

    # Small glowing green indicator dot near the arrow's tail so AlwaysFlow's arrow is distinct
    dot_cx = hx + 11.5 * s * scale
    dot_cy = hy + 14.0 * s * scale
    dot_r = 2.6 * s * scale
    draw.ellipse(
        (dot_cx - dot_r, dot_cy - dot_r, dot_cx + dot_r, dot_cy + dot_r),
        fill=(34, 197, 94, a_val),
    )

    # 3. Compact frosted pill badge next to the arrow
    clean_label = " ".join((label or "").split())[:26]
    if clean_label:
        font = _load_font(12 * s)
        bbox = draw.textbbox((0, 0), clean_label, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        pad_x, pad_y = 9 * s, 5 * s
        bx0 = hx + 22 * s
        by0 = hy + 16 * s
        bx1 = min(w - 4 * s, bx0 + tw + pad_x * 2)
        by1 = by0 + th + pad_y * 2
        draw.rounded_rectangle(
            (bx0, by0, bx1, by1),
            radius=10 * s,
            fill=(15, 23, 42, int(232 * opacity)),
            outline=(34, 197, 94, int(190 * opacity)),
            width=int(1.2 * s),
        )
        draw.text(
            (bx0 + pad_x, by0 + pad_y - bbox[1]),
            clean_label,
            font=font,
            fill=(248, 250, 252, a_val),
        )

    return img.resize((WIN_W, WIN_H), Image.Resampling.LANCZOS)


class WindowsArrowOverlay:
    """Thread-safe visual pointer & touch ripple overlay for Windows."""

    def __init__(self) -> None:
        self._q: queue.Queue[tuple] = queue.Queue()
        self._ready = threading.Event()
        self._stop = threading.Event()
        self._error: str | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> "WindowsArrowOverlay":
        if self._thread is not None:
            return self
        self._thread = threading.Thread(target=self._run, name="alwaysflow-arrow-overlay", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=3.0)
        return self

    def stop(self) -> None:
        self._stop.set()
        self._q.put(("quit",))
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None

    def move_to(self, x: float, y: float, label: str = "") -> None:
        self._q.put(("move", float(x), float(y), label))

    def touch_at(self, x: float, y: float, label: str = "Click", pressed: bool = True) -> None:
        self._q.put(("touch", float(x), float(y), label, pressed))

    def release_at(self, x: float | None = None, y: float | None = None, label: str = "") -> None:
        self._q.put(("release", x, y, label))

    def hide(self) -> None:
        self._q.put(("hide",))

    def _run(self) -> None:
        try:
            ensure_dpi_aware()
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
            kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

            user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user32.DefWindowProcW.restype = LRESULT
            user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
            user32.RegisterClassExW.restype = wintypes.ATOM
            user32.CreateWindowExW.argtypes = [
                wintypes.DWORD,
                wintypes.LPCWSTR,
                wintypes.LPCWSTR,
                wintypes.DWORD,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                wintypes.HWND,
                wintypes.HMENU,
                wintypes.HINSTANCE,
                wintypes.LPVOID,
            ]
            user32.CreateWindowExW.restype = wintypes.HWND
            user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
            user32.SetWindowPos.argtypes = [
                wintypes.HWND,
                wintypes.HWND,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                ctypes.c_int,
                wintypes.UINT,
            ]
            user32.UpdateLayeredWindow.argtypes = [
                wintypes.HWND,
                wintypes.HDC,
                ctypes.POINTER(POINT),
                ctypes.POINTER(SIZE),
                wintypes.HDC,
                ctypes.POINTER(POINT),
                wintypes.COLORREF,
                ctypes.POINTER(BLENDFUNCTION),
                wintypes.DWORD,
            ]
            user32.UpdateLayeredWindow.restype = wintypes.BOOL
            user32.PeekMessageW.argtypes = [
                ctypes.POINTER(wintypes.MSG),
                wintypes.HWND,
                wintypes.UINT,
                wintypes.UINT,
                wintypes.UINT,
            ]
            user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
            user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
            user32.DestroyWindow.argtypes = [wintypes.HWND]
            user32.GetDC.argtypes = [wintypes.HWND]
            user32.GetDC.restype = wintypes.HDC
            user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
            gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
            gdi32.CreateCompatibleDC.restype = wintypes.HDC
            gdi32.DeleteDC.argtypes = [wintypes.HDC]
            gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
            gdi32.SelectObject.restype = wintypes.HGDIOBJ
            gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
            gdi32.CreateDIBSection.argtypes = [
                wintypes.HDC,
                ctypes.POINTER(BITMAPINFO),
                wintypes.UINT,
                ctypes.POINTER(ctypes.c_void_p),
                wintypes.HANDLE,
                wintypes.DWORD,
            ]
            gdi32.CreateDIBSection.restype = wintypes.HBITMAP
            kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
            kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE

            def wnd_proc(hwnd, msg, wparam, lparam):
                return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

            proc = WNDPROC(wnd_proc)
            hinst = kernel32.GetModuleHandleW(None)
            cls_name = f"AlwaysFlowTouchArrow_{id(self)}"
            wc = WNDCLASSEXW()
            wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
            wc.lpfnWndProc = proc
            wc.hInstance = hinst
            wc.lpszClassName = cls_name
            user32.RegisterClassExW(ctypes.byref(wc))

            ex_style = WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW
            hwnd = user32.CreateWindowExW(
                ex_style, cls_name, "AlwaysFlow Arrow", WS_POPUP, 0, 0, WIN_W, WIN_H, None, None, hinst, None
            )
            if not hwnd:
                raise OSError(ctypes.get_last_error(), "CreateWindowExW failed")

            screen_dc = user32.GetDC(None)
            mem_dc = gdi32.CreateCompatibleDC(screen_dc)
            bmi = BITMAPINFO()
            bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi.bmiHeader.biWidth = WIN_W
            bmi.bmiHeader.biHeight = -WIN_H  # top-down DIB
            bmi.bmiHeader.biPlanes = 1
            bmi.bmiHeader.biBitCount = 32
            bmi.bmiHeader.biCompression = BI_RGB
            bits_ptr = ctypes.c_void_p()
            hbmp = gdi32.CreateDIBSection(mem_dc, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits_ptr), None, 0)
            old_bmp = gdi32.SelectObject(mem_dc, hbmp)

            def push_frame(x: float, y: float, img: Image.Image) -> None:
                bgra = _premultiplied_bgra(img)
                ctypes.memmove(bits_ptr, bgra, len(bgra))
                pt_dst = POINT(int(round(x)) - HOTSPOT_X, int(round(y)) - HOTSPOT_Y)
                sz = SIZE(WIN_W, WIN_H)
                pt_src = POINT(0, 0)
                blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
                user32.UpdateLayeredWindow(
                    hwnd,
                    screen_dc,
                    ctypes.byref(pt_dst),
                    ctypes.byref(sz),
                    mem_dc,
                    ctypes.byref(pt_src),
                    0,
                    ctypes.byref(blend),
                    ULW_ALPHA,
                )
                user32.SetWindowPos(
                    hwnd,
                    wintypes.HWND(HWND_TOPMOST),
                    pt_dst.x,
                    pt_dst.y,
                    WIN_W,
                    WIN_H,
                    SWP_NOACTIVATE | SWP_SHOWWINDOW,
                )

            self._ready.set()

            visible = False
            cur_x = 0.0
            cur_y = 0.0
            start_x = 0.0
            start_y = 0.0
            target_x = 0.0
            target_y = 0.0
            glide_start = 0.0
            glide_dur = 0.14
            label = ""
            pressed = False
            ripple_start: float | None = None
            last_activity = 0.0
            last_render_key: tuple | None = None
            msg = wintypes.MSG()

            while not self._stop.is_set():
                while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                    if msg.message == WM_QUIT:
                        self._stop.set()
                        break
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))

                now = time.monotonic()
                while True:
                    try:
                        ev = self._q.get_nowait()
                    except queue.Empty:
                        break
                    kind = ev[0]
                    if kind == "quit":
                        self._stop.set()
                        break
                    if kind == "hide":
                        visible = False
                        user32.ShowWindow(hwnd, SW_HIDE)
                        last_render_key = None
                        continue
                    if kind == "move":
                        _, nx, ny, lbl = ev
                        if not visible:
                            cur_x, cur_y = nx, ny
                        start_x, start_y = cur_x, cur_y
                        target_x, target_y = nx, ny
                        glide_start = now
                        glide_dur = 0.035 if math.hypot(nx - cur_x, ny - cur_y) > 4 else 0.005
                        if lbl:
                            label = lbl
                        pressed = False
                        visible = True
                        last_activity = now
                    elif kind == "touch":
                        _, nx, ny, lbl, is_pressed = ev
                        if not visible:
                            cur_x, cur_y = nx, ny
                        start_x, start_y = cur_x, cur_y
                        target_x, target_y = nx, ny
                        glide_start = now
                        glide_dur = 0.03 if math.hypot(nx - cur_x, ny - cur_y) > 4 else 0.0
                        label = lbl
                        pressed = bool(is_pressed)
                        ripple_start = now
                        visible = True
                        last_activity = now
                    elif kind == "release":
                        _, nx, ny, lbl = ev
                        if nx is not None and ny is not None:
                            target_x, target_y = float(nx), float(ny)
                            cur_x, cur_y = target_x, target_y
                        if lbl:
                            label = lbl
                        pressed = False
                        last_activity = now

                if self._stop.is_set():
                    break

                if visible:
                    idle = now - last_activity
                    if idle >= IDLE_HIDE_S:
                        visible = False
                        user32.ShowWindow(hwnd, SW_HIDE)
                        last_render_key = None
                    else:
                        if glide_dur > 0:
                            t = min(1.0, (now - glide_start) / glide_dur)
                            eased = 1.0 - (1.0 - t) ** 3
                            cur_x = start_x + (target_x - start_x) * eased
                            cur_y = start_y + (target_y - start_y) * eased
                        else:
                            cur_x, cur_y = target_x, target_y

                        rip: float | None = None
                        if ripple_start is not None:
                            rp = (now - ripple_start) / RIPPLE_DURATION_S
                            if rp <= 1.0:
                                rip = rp
                            else:
                                ripple_start = None

                        fade_t = max(0.0, idle - (IDLE_HIDE_S - 0.35)) / 0.35
                        opacity = max(0.05, 1.0 - fade_t) if idle > IDLE_HIDE_S - 0.35 else 1.0
                        render_key = (
                            round(cur_x),
                            round(cur_y),
                            label,
                            pressed,
                            None if rip is None else round(rip, 2),
                            round(opacity, 2),
                        )
                        if render_key != last_render_key:
                            frame = render_arrow_frame(
                                label=label,
                                ripple_progress=rip,
                                pressed=pressed,
                                opacity=opacity,
                            )
                            push_frame(cur_x, cur_y, frame)
                            last_render_key = render_key

                time.sleep(0.016 if visible else 0.04)

            gdi32.SelectObject(mem_dc, old_bmp)
            gdi32.DeleteObject(hbmp)
            gdi32.DeleteDC(mem_dc)
            user32.ReleaseDC(None, screen_dc)
            user32.DestroyWindow(hwnd)
        except Exception as exc:
            self._error = str(exc)
            self._ready.set()
