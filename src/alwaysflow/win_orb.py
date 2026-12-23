"""AlwaysFlow clickable breathing working orb (Win32 per-pixel alpha layered window)."""

from __future__ import annotations

import ctypes
import math
import queue
import threading
import time
from ctypes import wintypes
from pathlib import Path
from typing import Callable

from PIL import Image, ImageDraw, ImageFilter

from ._win32 import ensure_dpi_aware
from .win_overlay import (
    AC_SRC_ALPHA,
    AC_SRC_OVER,
    BI_RGB,
    BITMAPINFO,
    BITMAPINFOHEADER,
    BLENDFUNCTION,
    DIB_RGB_COLORS,
    HWND_TOPMOST,
    PM_REMOVE,
    POINT,
    SIZE,
    SW_HIDE,
    SW_SHOWNOACTIVATE,
    SWP_NOACTIVATE,
    SWP_NOZORDER,
    SWP_SHOWWINDOW,
    ULW_ALPHA,
    WM_QUIT,
    WNDCLASSEXW,
    WNDPROC,
    WS_EX_LAYERED,
    WS_EX_NOACTIVATE,
    WS_EX_TOOLWINDOW,
    WS_EX_TOPMOST,
    WS_POPUP,
    _premultiplied_bgra,
)

ORB_SIZE = 136
SUPERSAMPLE = 2
SWP_NOSIZE = 0x0001
WM_SETCURSOR = 0x0020
WM_MOUSEACTIVATE = 0x0021
MA_NOACTIVATE = 3
WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_LBUTTONUP = 0x0202
IDC_HAND = 32649
HTCLIENT = 1


def alwaysflow_asset(name: str) -> Path | None:
    """Resolve an AlwaysFlow asset path inside the repo if present."""
    candidates = [
        Path(__file__).resolve().parents[2] / "assets" / name,
        Path.cwd() / "assets" / name,
    ]
    for p in candidates:
        if p.exists():
            return p
    return None


def _lerp_rgb(c1: tuple[int, int, int], c2: tuple[int, int, int], t: float) -> tuple[int, int, int]:
    t = max(0.0, min(1.0, t))
    return (
        int(round(c1[0] + (c2[0] - c1[0]) * t)),
        int(round(c1[1] + (c2[1] - c1[1]) * t)),
        int(round(c1[2] + (c2[2] - c1[2]) * t)),
    )


_GRADIENT_STOPS: tuple[tuple[int, int, int], ...] = (
    (255, 77, 109),   # coral flame
    (255, 158, 68),   # warm amber
    (6, 182, 212),    # electric cyan
    (99, 102, 241),   # indigo
    (168, 85, 247),   # violet
    (255, 77, 109),   # loop cleanly
)


def _sweep_color(frac: float) -> tuple[int, int, int]:
    frac = frac % 1.0
    n = len(_GRADIENT_STOPS) - 1
    pos = frac * n
    idx = int(pos)
    return _lerp_rgb(_GRADIENT_STOPS[idx], _GRADIENT_STOPS[idx + 1], pos - idx)


class OrbRenderer:
    """Pre-renders heavy gradient/glow layers once so 25 FPS updates stay <1.5 ms."""

    def __init__(self) -> None:
        s = SUPERSAMPLE
        w = ORB_SIZE * s
        h = ORB_SIZE * s
        self.w = w
        self.h = h
        cx, cy = w / 2.0, h / 2.0

        # 1. Pre-render smooth sweep gradient ring (r = 35..41 -> 70..82 px at 2x)
        ring = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d_ring = ImageDraw.Draw(ring)
        segments = 120
        r_outer = 41 * s
        r_inner = 35 * s
        bbox = (cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer)
        step = 360.0 / segments
        for i in range(segments):
            a0 = i * step
            a1 = a0 + step + 1.2
            col = _sweep_color(i / segments) + (255,)
            d_ring.pieslice(bbox, start=a0, end=a1, fill=col)
        cut = Image.new("L", (w, h), 0)
        dc = ImageDraw.Draw(cut)
        dc.ellipse((cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer), fill=255)
        dc.ellipse((cx - r_inner, cy - r_inner, cx + r_inner, cy + r_inner), fill=0)
        ring.putalpha(cut)
        self._ring_base = ring

        # 2. Pre-render soft outer breathing halo well inside canvas bounds (never clips corners)
        halo = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        dh = ImageDraw.Draw(halo)
        r_halo = 46 * s
        for i in range(0, segments, 2):
            a0 = i * step
            a1 = a0 + step * 2 + 1.5
            col = _sweep_color(i / segments) + (185,)
            dh.pieslice((cx - r_halo, cy - r_halo, cx + r_halo, cy + r_halo), start=a0, end=a1, fill=col)
        halo_cut = Image.new("L", (w, h), 0)
        dhc = ImageDraw.Draw(halo_cut)
        dhc.ellipse((cx - r_halo, cy - r_halo, cx + r_halo, cy + r_halo), fill=255)
        dhc.ellipse((cx - (35 * s), cy - (35 * s), cx + (35 * s), cy + (35 * s)), fill=0)
        halo.putalpha(halo_cut)
        halo = halo.filter(ImageFilter.GaussianBlur(7 * s))
        vig = Image.new("L", (w, h), 0)
        dv = ImageDraw.Draw(vig)
        r_max = int(w * 0.48)
        for rad in range(r_max, int(33 * s), -2):
            frac = max(0.0, min(1.0, (r_max - rad) / max(1.0, r_max - 38 * s)))
            val = int((frac ** 1.3) * 255)
            dv.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), fill=val)
        _, _, _, ha = halo.split()
        ha_px = ha.tobytes()
        v_px = vig.tobytes()
        halo.putalpha(Image.frombytes("L", (w, h), bytes((ha_px[i] * v_px[i]) // 255 for i in range(len(ha_px)))))
        self._halo_base = halo

        # 3. Inner dark medallion + AlwaysFlow mascot logo
        core = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        dcore = ImageDraw.Draw(core)
        r_core = 35 * s
        dcore.ellipse(
            (cx - r_core, cy - r_core, cx + r_core, cy + r_core),
            fill=(15, 23, 42, 250),
            outline=(51, 65, 85, 210),
            width=s,
        )
        self._core_base = core

        logo_path = alwaysflow_asset("alwaysflow_logo.png")
        self._logo_frames: list[Image.Image] = []
        if logo_path is not None:
            logo_src = Image.open(logo_path).convert("RGBA")
            for k in range(9):
                t = k / 8.0
                sz = int(round((58 + t * 5.0) * s))
                self._logo_frames.append(logo_src.resize((sz, sz), Image.Resampling.LANCZOS))

    def render(self, angle_deg: float, breath: float, paused: bool = False) -> Image.Image:
        """Render one 1x RGBA frame (`ORB_SIZE x ORB_SIZE`) with animated ring + breathing pulse."""
        breath = max(0.0, min(1.0, breath))
        canvas = Image.new("RGBA", (self.w, self.h), (0, 0, 0, 0))

        # Expand & pulse outer halo
        halo = self._halo_base.rotate(-angle_deg * 0.65, resample=Image.Resampling.BILINEAR)
        scale = 0.90 + 0.16 * breath
        if abs(scale - 1.0) > 0.01:
            sw = max(4, int(round(self.w * scale)))
            sh = max(4, int(round(self.h * scale)))
            scaled = halo.resize((sw, sh), Image.Resampling.BILINEAR)
            ox = (self.w - sw) // 2
            oy = (self.h - sh) // 2
            if ox >= 0:
                halo = Image.new("RGBA", (self.w, self.h), (0, 0, 0, 0))
                halo.paste(scaled, (ox, oy), scaled)
            else:
                cx0 = (-ox)
                cy0 = (-oy)
                halo = scaled.crop((cx0, cy0, cx0 + self.w, cy0 + self.h))
        # Modulate halo alpha smoothly
        r, g, b, a = halo.split()
        alpha_factor = 0.42 + 0.56 * breath
        if paused:
            alpha_factor *= 0.45
        a = a.point(lambda p: int(p * alpha_factor))
        halo.putalpha(a)
        canvas = Image.alpha_composite(canvas, halo)

        # Rotating gradient ring (subtle pulse expansion)
        ring_scale = 0.985 + 0.03 * breath
        ring = self._ring_base.rotate(-angle_deg, resample=Image.Resampling.BILINEAR)
        if abs(ring_scale - 1.0) > 0.005:
            rw = int(round(self.w * ring_scale))
            rh = int(round(self.h * ring_scale))
            scaled_r = ring.resize((rw, rh), Image.Resampling.BILINEAR)
            ox = (self.w - rw) // 2
            oy = (self.h - rh) // 2
            ring = Image.new("RGBA", (self.w, self.h), (0, 0, 0, 0))
            if ox >= 0:
                ring.paste(scaled_r, (ox, oy), scaled_r)
            else:
                ring.paste(scaled_r.crop((-ox, -oy, -ox + self.w, -oy + self.h)), (0, 0))
        canvas = Image.alpha_composite(canvas, ring)

        # Center medallion + mascot
        canvas = Image.alpha_composite(canvas, self._core_base)
        if self._logo_frames:
            idx = min(len(self._logo_frames) - 1, max(0, int(round(breath * (len(self._logo_frames) - 1)))))
            logo = self._logo_frames[idx]
            lx = (self.w - logo.width) // 2
            ly = (self.h - logo.height) // 2
            canvas.paste(logo, (lx, ly), logo)

        if paused:
            d = ImageDraw.Draw(canvas)
            s = SUPERSAMPLE
            px0, py0 = self.w // 2, int((ORB_SIZE // 2 + 27) * s)
            bw, bh = 9 * s, 5 * s
            d.rounded_rectangle((px0 - bw, py0 - bh, px0 + bw, py0 + bh), radius=3 * s, fill=(245, 158, 11, 240))

        return canvas.resize((ORB_SIZE, ORB_SIZE), Image.Resampling.LANCZOS)


class WindowsWorkingOrb:
    """Clickable, draggable per-pixel alpha breathing AlwaysFlow orb."""

    def __init__(self, on_click: Callable[[], None] | None = None) -> None:
        self._on_click = on_click
        self._q: queue.Queue[tuple[str, tuple]] = queue.Queue()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._hwnd: int | None = None
        self._pos: tuple[int, int] = (100, 100)
        self._visible = False
        self._paused = False
        self._error: str | None = None
        self._ready = threading.Event()

    def start(self) -> WindowsWorkingOrb:
        if self._thread is not None:
            return self
        self._thread = threading.Thread(target=self._run, name="alwaysflow-orb", daemon=True)
        self._thread.start()
        self._ready.wait(timeout=2.0)
        return self

    def stop(self) -> None:
        self._stop.set()
        self._q.put(("quit", ()))
        if self._thread is not None:
            self._thread.join(timeout=1.5)
            self._thread = None

    @property
    def hwnd(self) -> int | None:
        return self._hwnd if self._visible else None

    def rect(self) -> tuple[int, int, int, int] | None:
        if not self._visible:
            return None
        x, y = self._pos
        return (x, y, x + ORB_SIZE, y + ORB_SIZE)

    def position(self) -> tuple[int, int]:
        return self._pos

    def show_at(self, x: int, y: int) -> None:
        self._pos = (int(x), int(y))
        self._visible = True
        self._q.put(("show", (int(x), int(y))))

    def set_paused(self, paused: bool) -> None:
        self._paused = bool(paused)
        self._q.put(("paused", (bool(paused),)))

    def hide(self) -> None:
        self._visible = False
        self._q.put(("hide", ()))

    def _run(self) -> None:
        ensure_dpi_aware()
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

        kernel32.GetModuleHandleW.argtypes = [wintypes.LPCWSTR]
        kernel32.GetModuleHandleW.restype = wintypes.HMODULE
        user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        user32.DefWindowProcW.restype = ctypes.c_ssize_t
        user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
        user32.RegisterClassExW.restype = wintypes.ATOM
        user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
        user32.CreateWindowExW.argtypes = [
            wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
            wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID,
        ]
        user32.CreateWindowExW.restype = wintypes.HWND
        user32.DestroyWindow.argtypes = [wintypes.HWND]
        user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
        user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
        user32.SetCursor.argtypes = [wintypes.HANDLE]
        user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, wintypes.LPCWSTR]
        user32.LoadCursorW.restype = wintypes.HANDLE
        user32.SetCapture.argtypes = [wintypes.HWND]
        user32.SetCapture.restype = wintypes.HWND
        user32.ReleaseCapture.argtypes = []
        user32.GetDC.argtypes = [wintypes.HWND]
        user32.GetDC.restype = wintypes.HDC
        user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
        user32.SetWindowPos.argtypes = [
            wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.UINT
        ]
        user32.UpdateLayeredWindow.argtypes = [
            wintypes.HWND, wintypes.HDC, ctypes.POINTER(POINT), ctypes.POINTER(SIZE),
            wintypes.HDC, ctypes.POINTER(POINT), wintypes.COLORREF, ctypes.POINTER(BLENDFUNCTION), wintypes.DWORD,
        ]
        user32.PeekMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT, wintypes.UINT]
        user32.TranslateMessage.argtypes = [ctypes.POINTER(wintypes.MSG)]
        user32.DispatchMessageW.argtypes = [ctypes.POINTER(wintypes.MSG)]
        gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
        gdi32.CreateCompatibleDC.restype = wintypes.HDC
        gdi32.DeleteDC.argtypes = [wintypes.HDC]
        gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
        gdi32.SelectObject.restype = wintypes.HGDIOBJ
        gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
        gdi32.CreateDIBSection.argtypes = [
            wintypes.HDC, ctypes.POINTER(BITMAPINFO), wintypes.UINT, ctypes.POINTER(ctypes.c_void_p),
            wintypes.HANDLE, wintypes.DWORD,
        ]
        gdi32.CreateDIBSection.restype = wintypes.HBITMAP

        hinst = kernel32.GetModuleHandleW(None)
        cls_name = f"AlwaysFlowOrb_{int(time.monotonic() * 1000)}"
        hand_cursor = user32.LoadCursorW(None, ctypes.cast(IDC_HAND, wintypes.LPCWSTR))

        drag_state = {"down": False, "cx0": 0, "cy0": 0, "wx0": 0, "wy0": 0, "moved": False}
        hwnd_holder: dict[str, int] = {"hwnd": 0}

        @WNDPROC
        def wndproc(hwnd, msg, wp, lp):
            if msg == WM_MOUSEACTIVATE:
                return MA_NOACTIVATE
            if msg == WM_SETCURSOR and (lp & 0xFFFF) == HTCLIENT and hand_cursor:
                user32.SetCursor(hand_cursor)
                return 1
            if msg == WM_LBUTTONDOWN:
                pt = POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                drag_state["down"] = True
                drag_state["moved"] = False
                drag_state["cx0"] = pt.x
                drag_state["cy0"] = pt.y
                drag_state["wx0"], drag_state["wy0"] = self._pos
                user32.SetCapture(hwnd)
                return 0
            if msg == WM_MOUSEMOVE and drag_state["down"]:
                pt = POINT()
                user32.GetCursorPos(ctypes.byref(pt))
                dx = pt.x - drag_state["cx0"]
                dy = pt.y - drag_state["cy0"]
                if abs(dx) > 5 or abs(dy) > 5:
                    drag_state["moved"] = True
                if drag_state["moved"]:
                    nx = drag_state["wx0"] + dx
                    ny = drag_state["wy0"] + dy
                    self._pos = (nx, ny)
                    user32.SetWindowPos(
                        hwnd, HWND_TOPMOST, nx, ny, 0, 0, SWP_NOSIZE | SWP_NOACTIVATE
                    )
                return 0
            if msg == WM_LBUTTONUP and drag_state["down"]:
                was_click = not drag_state["moved"]
                drag_state["down"] = False
                user32.ReleaseCapture()
                if was_click and self._on_click is not None:
                    try:
                        self._on_click()
                    except Exception:
                        pass
                return 0
            if msg == WM_QUIT:
                user32.PostQuitMessage(0)
                return 0
            return user32.DefWindowProcW(hwnd, msg, wp, lp)

        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = wndproc
        wc.hInstance = hinst
        wc.lpszClassName = cls_name
        atom = user32.RegisterClassExW(ctypes.byref(wc))
        if not atom:
            self._error = "RegisterClassExW failed"
            self._ready.set()
            return

        ex_style = WS_EX_TOPMOST | WS_EX_TOOLWINDOW | WS_EX_LAYERED | WS_EX_NOACTIVATE
        hwnd = user32.CreateWindowExW(
            ex_style, cls_name, "AlwaysFlowOrb", WS_POPUP,
            self._pos[0], self._pos[1], ORB_SIZE, ORB_SIZE, None, None, hinst, None,
        )
        if not hwnd:
            self._error = "CreateWindowExW failed"
            user32.UnregisterClassW(cls_name, hinst)
            self._ready.set()
            return

        self._hwnd = int(hwnd)
        hwnd_holder["hwnd"] = int(hwnd)
        renderer = OrbRenderer()
        self._ready.set()

        screen_dc = user32.GetDC(None)
        mem_dc = gdi32.CreateCompatibleDC(screen_dc)
        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = ORB_SIZE
        bmi.bmiHeader.biHeight = -ORB_SIZE
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = BI_RGB
        bits_ptr = ctypes.c_void_p()
        hbmp = gdi32.CreateDIBSection(mem_dc, ctypes.byref(bmi), DIB_RGB_COLORS, ctypes.byref(bits_ptr), None, 0)
        old_bmp = gdi32.SelectObject(mem_dc, hbmp)

        def push_frame(img: Image.Image) -> None:
            raw = _premultiplied_bgra(img)
            ctypes.memmove(bits_ptr, raw, len(raw))
            pt_dst = POINT(self._pos[0], self._pos[1])
            pt_src = POINT(0, 0)
            sz = SIZE(ORB_SIZE, ORB_SIZE)
            blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
            user32.UpdateLayeredWindow(
                hwnd, screen_dc, ctypes.byref(pt_dst), ctypes.byref(sz),
                mem_dc, ctypes.byref(pt_src), 0, ctypes.byref(blend), ULW_ALPHA,
            )

        msg = wintypes.MSG()
        t0 = time.monotonic()
        last_paint = 0.0
        try:
            while not self._stop.is_set():
                while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_REMOVE):
                    if msg.message == WM_QUIT:
                        self._stop.set()
                        break
                    user32.TranslateMessage(ctypes.byref(msg))
                    user32.DispatchMessageW(ctypes.byref(msg))

                while True:
                    try:
                        kind, args = self._q.get_nowait()
                    except queue.Empty:
                        break
                    if kind == "quit":
                        self._stop.set()
                    elif kind == "show":
                        self._pos = (args[0], args[1])
                        self._visible = True
                        last_paint = 0.0
                        user32.ShowWindow(hwnd, SW_SHOWNOACTIVATE)
                        user32.SetWindowPos(
                            hwnd, HWND_TOPMOST, self._pos[0], self._pos[1], ORB_SIZE, ORB_SIZE,
                            SWP_NOACTIVATE | SWP_SHOWWINDOW | SWP_NOZORDER,
                        )
                    elif kind == "paused":
                        self._paused = args[0]
                    elif kind == "hide":
                        self._visible = False
                        user32.ShowWindow(hwnd, SW_HIDE)

                if self._stop.is_set():
                    break

                now = time.monotonic()
                if self._visible and (now - last_paint) >= 0.038:
                    elapsed = now - t0
                    angle = (elapsed * 135.0) % 360.0 if not self._paused else (elapsed * 20.0) % 360.0
                    breath = 0.5 + 0.5 * math.sin(elapsed * 2.0 * math.pi / 1.7)
                    img = renderer.render(angle_deg=angle, breath=breath, paused=self._paused)
                    push_frame(img)
                    last_paint = now
                time.sleep(0.015)
        finally:
            self._visible = False
            self._hwnd = None
            gdi32.SelectObject(mem_dc, old_bmp)
            gdi32.DeleteObject(hbmp)
            gdi32.DeleteDC(mem_dc)
            user32.ReleaseDC(None, screen_dc)
            user32.DestroyWindow(hwnd)
            user32.UnregisterClassW(cls_name, hinst)
