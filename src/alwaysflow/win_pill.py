"""Floating Windows Pill UI + visual touch arrow + whole-laptop live runner."""

from __future__ import annotations

import asyncio
import ctypes
import io
import os
import queue
import sys
import threading
import time
import tkinter as tk
from ctypes import wintypes
from pathlib import Path

from . import __version__
from ._win32 import OUR_TAG, ensure_dpi_aware
from .act.executor import Executor
from .act.interrupt import UserInputMonitor
from .act.open_win import open_target_windows
from .act.win_uia import LiveWinElementStore, WinUIAService, execute_win_element_command
from .act.windows import WindowsBackend
from .audio.stt import make_stt, missing_key as stt_missing_key
from .brain import Brain, BrainConfig, Printer
from .capture.backends import make_backend
from .capture.capturer import Capturer
from .capture.displays import cursor_position, pick_display
from .capture.gate import ChangeGate
from .capture.ring import FrameRing
from .clock import SessionClock
from .commands import Command
from .config import Config, load_config, split_spec
from .decide import get_decider
from .providers import get_provider
from .providers._http import aclose_all
from .safety import KillSwitch, SafetyGate
from .tasks import TaskStore
from .telemetry import Telemetry
from .token_opt import (
    QuotaStatus,
    describe_model_api,
    fetch_openrouter_quota,
    get_token_budget,
    load_alwaysflow_prefs,
    save_alwaysflow_prefs,
)
from .win_dashboard import AlwaysFlowDashboard
from .win_orb import ORB_SIZE, WindowsWorkingOrb, alwaysflow_asset
from .win_overlay import WindowsArrowOverlay
from .win_speech import WindowsSpeechRecognizer, record_microphone

from PIL import Image, ImageTk

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WM_HOTKEY = 0x0312
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
VK_SPACE = 0x20
VK_P = 0x50
HOTKEY_SPEAK_ID = 0x4601
HOTKEY_PAUSE_ID = 0x4602

SPI_GETWORKAREA = 0x0030

_ENV_KEYS = (
    "OPENROUTER_API_KEY",
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "CLAUDE_API_KEY",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "DEEPSEEK_API_KEY",
    "AI_GATEWAY_API_KEY",
    "OPENAI_COMPATIBLE_API_KEY",
    "TYPESAFE_API_KEY",
    "ALWAYSFLOW_PROVIDER",
    "ALWAYSFLOW_DECIDER",
    "ALWAYSFLOW_STT",
    "ALWAYSFLOW_STT_LANGUAGE",
    "ALWAYSFLOW_CONFIRMATIONS",
)


def _resolve_writable_runs_dir(cfg: Config) -> str:
    """Resolve `cfg.runs_dir` to a writable absolute directory (never fails in System32)."""
    raw = str(getattr(cfg, "runs_dir", "") or "runs")
    p = Path(raw)
    candidates: list[Path] = []
    if p.is_absolute():
        candidates.append(p)
    else:
        candidates.append(Path(__file__).resolve().parents[2] / p)
        candidates.append(Path.cwd() / p)
    data_dir = Path(getattr(cfg, "data_dir", "") or (Path.home() / ".alwaysflow"))
    candidates.append(data_dir / "runs")
    candidates.append(Path.home() / ".alwaysflow" / "runs")
    for cand in candidates:
        try:
            cand.mkdir(parents=True, exist_ok=True)
            probe = cand / ".write_probe"
            probe.write_text("", encoding="utf-8")
            probe.unlink(missing_ok=True)
            return str(cand)
        except OSError:
            continue
    return str(Path.home() / ".alwaysflow" / "runs")


def load_user_env_into_process() -> None:
    """Load missing API keys/AlwaysFlow vars from HKCU\\Environment on Windows."""
    if sys.platform != "win32":
        return
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
            for name in _ENV_KEYS:
                if os.environ.get(name):
                    continue
                try:
                    val, _ = winreg.QueryValueEx(key, name)
                    if isinstance(val, str) and val.strip():
                        os.environ[name] = val.strip()
                except OSError:
                    continue
    except OSError:
        pass


def _command_label(cmd: Command) -> str:
    v = cmd.verb
    if v == "click":
        btn = cmd.args.get("button", "left")
        cnt = cmd.args.get("count", 1)
        if cnt == 2:
            return "Double Click"
        if btn == "right":
            return "Right Click"
        return "Click"
    if v == "double":
        return "Double Click"
    if v == "drag":
        return "Drag"
    if v == "scroll":
        return "Scroll"
    if v == "type":
        return "Type"
    if v == "move":
        return "Move"
    if v == "press":
        keys = "+".join(cmd.args.get("keys", []))
        return f"Press {keys}" if keys else "Key"
    if v == "el_press":
        return f"Click #{cmd.args.get('el', '')}".strip()
    if v == "el_type":
        return f"Type #{cmd.args.get('el', '')}".strip()
    if v == "el_focus":
        return f"Focus #{cmd.args.get('el', '')}".strip()
    if v == "open":
        return f"Open {cmd.args.get('text', '')}"[:24]
    return v.title()


def _work_area() -> tuple[int, int, int, int]:
    rect = wintypes.RECT()
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    if user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(rect), 0):
        return rect.left, rect.top, rect.right, rect.bottom
    return 0, 0, user32.GetSystemMetrics(0), user32.GetSystemMetrics(1)


class _TrackedWindowsBackend(WindowsBackend):
    """WindowsBackend wrapper that reports pointer/scroll/type coordinates to the overlay
    and prevents AlwaysFlow from ever clicking or closing its own Pill UI."""

    def __init__(self, overlay: WindowsArrowOverlay, pill_rect_getter=None, on_status=None) -> None:
        super().__init__()
        self._overlay = overlay
        self._pill_rect_getter = pill_rect_getter
        self._on_status = on_status
        self._last_xy: tuple[float, float] | None = None

    def _in_pill(self, x: float, y: float) -> bool:
        if self._pill_rect_getter is None:
            return False
        rect = self._pill_rect_getter()
        if rect is None:
            return False
        left, top, right, bottom = rect
        pad = 6
        return (left - pad) <= x <= (right + pad) and (top - pad) <= y <= (bottom + pad)

    def _reject_if_on_pill(self, x: float, y: float) -> None:
        if self._in_pill(x, y):
            raise ValueError("cannot click the AlwaysFlow window itself; target the app behind it")

    def _fallback_scroll_xy(self) -> tuple[float, float]:
        left, top, width, height = self._virtual_screen()
        return left + width / 2.0, top + height / 2.0

    def post(self, e) -> None:
        if e.x is not None and e.y is not None:
            ex, ey = float(e.x), float(e.y)
            if e.kind == "scroll" and self._in_pill(ex, ey):
                ex, ey = self._fallback_scroll_xy()
                e = type(e)(
                    kind=e.kind,
                    x=ex,
                    y=ey,
                    button=e.button,
                    click_state=e.click_state,
                    keycode=e.keycode,
                    key=e.key,
                    flags=e.flags,
                    text=e.text,
                    dx=e.dx,
                    dy=e.dy,
                    ms=e.ms,
                )
            elif e.kind in {"mouse_move", "mouse_drag", "mouse_down", "mouse_up"}:
                self._reject_if_on_pill(ex, ey)
            self._last_xy = (ex, ey)
        xy = self._last_xy
        if e.kind == "mouse_move" and xy is not None:
            self._overlay.move_to(xy[0], xy[1], "Move")
        elif e.kind == "mouse_drag" and xy is not None:
            self._overlay.move_to(xy[0], xy[1], "Drag")
        elif e.kind == "mouse_down" and xy is not None:
            lbl = "Right Click" if e.button == "right" else "Click"
            self._overlay.touch_at(xy[0], xy[1], lbl, pressed=True)
        elif e.kind == "mouse_up" and xy is not None:
            time.sleep(0.018)
            self._overlay.release_at(xy[0], xy[1])
        elif e.kind == "scroll" and xy is not None:
            self._overlay.touch_at(xy[0], xy[1], "Scroll", pressed=False)
        elif e.kind == "unicode" and xy is not None:
            self._overlay.move_to(xy[0], xy[1], "Typing...")
        super().post(e)


class PillSessionRunner:
    """Runs AlwaysFlow tasks across the whole Windows desktop in a dedicated asyncio thread."""

    def __init__(
        self,
        cfg: Config,
        overlay: WindowsArrowOverlay,
        ui_queue: queue.Queue,
        own_hwnd_getter,
        confirm_fn,
        pill_rect_getter=None,
        orb_hwnd_getter=None,
        token_saver_getter=None,
    ) -> None:
        self.cfg = cfg
        self.overlay = overlay
        self.ui_queue = ui_queue
        self.own_hwnd_getter = own_hwnd_getter
        self.confirm_fn = confirm_fn
        self.pill_rect_getter = pill_rect_getter
        self.orb_hwnd_getter = orb_hwnd_getter
        self.token_saver_getter = token_saver_getter or (lambda: True)
        self._active_lock = threading.Lock()
        self._killswitch: KillSwitch | None = None
        self._unpaused = threading.Event()
        self._unpaused.set()
        self._thread: threading.Thread | None = None
        self._is_running = False

    @property
    def is_running(self) -> bool:
        return self._is_running

    @property
    def is_paused(self) -> bool:
        return self._is_running and not self._unpaused.is_set()

    def pause(self) -> None:
        if self._is_running:
            self._unpaused.clear()
            self._emit("paused", paused=True)

    def resume(self) -> None:
        if self._is_running:
            self._unpaused.set()
            self._emit("paused", paused=False)

    async def _wait_if_paused(self) -> None:
        while not self._unpaused.is_set():
            if self._killswitch is not None and self._killswitch.stopped:
                return
            await asyncio.sleep(0.05)

    def stop(self) -> None:
        self._unpaused.set()
        ks = self._killswitch
        if ks is not None:
            ks.trigger("stopped from pill")

    def start_task(self, text: str, target_hwnd: int | None = None) -> bool:
        with self._active_lock:
            if self._is_running:
                return False
            self._is_running = True
            self._unpaused.set()
        self._thread = threading.Thread(
            target=self._run_thread,
            args=(text, target_hwnd),
            name="alwaysflow-pill-task",
            daemon=True,
        )
        self._thread.start()
        return True

    def _emit(self, kind: str, **payload) -> None:
        self.ui_queue.put((kind, payload))

    def _run_thread(self, text: str, target_hwnd: int | None) -> None:
        try:
            asyncio.run(self._run_async(text, target_hwnd))
        except Exception as exc:
            self._emit("done", status="error", message=str(exc))
        finally:
            with self._active_lock:
                self._is_running = False
                self._killswitch = None

    async def _run_async(self, text: str, target_hwnd: int | None) -> None:
        cfg = self.cfg
        clock = SessionClock()
        try:
            tele = Telemetry(cfg.runs_dir, clock)
        except OSError:
            cfg.runs_dir = _resolve_writable_runs_dir(cfg)
            tele = Telemetry(cfg.runs_dir, clock)
        printer = Printer(clock, out=io.StringIO())

        # Restore focus to the last active non-pill window so typing/shortcuts don't hit the pill.
        if target_hwnd:
            try:
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                if user32.IsWindow(target_hwnd):
                    user32.SetForegroundWindow(target_hwnd)
                    await asyncio.sleep(0.08)
            except Exception:
                pass

        provider = get_provider(cfg.provider, cfg)
        if hasattr(provider, "on_failover"):
            provider.on_failover = lambda old_m, new_m: self._emit("failover", old=old_m, new=new_m)
        decider_spec = cfg.decider
        vendor, _ = split_spec(decider_spec)
        if vendor not in {"local", "heuristic", "none", "fake"} and cfg.api_key(vendor) is None:
            decider_spec = "local"
        decider = get_decider(decider_spec, cfg)

        display = pick_display(cfg.display)
        cap_backend = make_backend("mss", None)
        killswitch = KillSwitch()
        self._killswitch = killswitch

        eco_enabled = bool(self.token_saver_getter()) if self.token_saver_getter else True
        budget = get_token_budget(eco_enabled, cfg)

        backend = _TrackedWindowsBackend(self.overlay, pill_rect_getter=self.pill_rect_getter)
        uia_service: WinUIAService | None = None
        element_store: LiveWinElementStore | None = None
        if sys.platform == "win32":
            uia_service = WinUIAService(
                own_hwnd_getter=self.own_hwnd_getter,
                pill_rect_getter=self.pill_rect_getter,
                element_limit=budget.element_limit,
            )
            element_store = LiveWinElementStore(
                service=uia_service,
                display_getter=lambda: display,
                preferred_hwnd_getter=lambda: target_hwnd,
            )

        async def handle_element(ex: Executor, cmd: Command, frame, res) -> None:
            await execute_win_element_command(
                ex,
                cmd,
                frame,
                res,
                pill_rect_getter=self.pill_rect_getter,
                element_store=element_store,
            )

        def on_exec_event(ev, cmd: Command) -> None:
            lbl = _command_label(cmd)
            self._emit("status", state="acting", text=lbl)

        def tracked_open(target: str) -> tuple[str, str]:
            res_open = open_target_windows(target)
            if element_store is not None:
                element_store.mark_dirty()
            return res_open

        executor = Executor(
            backend,
            clock,
            killswitch,
            live=True,
            open_handler=tracked_open,
            element_handler=handle_element if element_store is not None else None,
            on_event=on_exec_event,
            pause_wait=self._wait_if_paused,
        )
        loop = asyncio.get_running_loop()

        def capture_lost() -> None:
            killswitch.trigger("screen capture failed")
            loop.call_soon_threadsafe(executor.release_all)

        ring = FrameRing(cfg.ring_size)
        fast_fps = max(float(cfg.fps), 10.0)
        capturer = Capturer(
            cap_backend,
            display,
            clock,
            ring,
            fps=fast_fps,
            max_edge=budget.max_edge,
            jpeg_quality=budget.jpeg_quality,
            gate=ChangeGate(min(cfg.change_threshold, 1.0), cfg.heartbeat_s),
            on_capture_lost=capture_lost,
        ).start()

        gate = SafetyGate(
            decider,
            threshold=cfg.risk_threshold,
            timeout_s=cfg.risk_timeout_s,
            mode="off" if not cfg.confirmations else cfg.risk_check,
            confirm=self.confirm_fn,
            live=True,
            confirmations=cfg.confirmations,
            fast_path=cfg.risk_fast_path,
        )
        # Fresh per-run task store so an unfinished/failed earlier prompt never hijacks new tasks.
        tasks = TaskStore(":memory:", session=tele.session_id)

        def safe_cursor() -> tuple[float, float]:
            cx, cy = cursor_position()
            if self.pill_rect_getter is not None:
                rect = self.pill_rect_getter()
                if rect is not None:
                    l, t, r, b = rect
                    if (l - 6) <= cx <= (r + 6) and (t - 6) <= cy <= (b + 6):
                        return display.x + display.width_pt / 2.0, display.y + display.height_pt / 2.0
            return cx, cy

        brain = Brain(
            provider=provider,
            decider=decider,
            ring=ring,
            executor=executor,
            gate=gate,
            clock=clock,
            telemetry=tele,
            tasks=tasks,
            killswitch=killswitch,
            printer=printer,
            cursor=safe_cursor,
            ax_chain=None,
            elements=element_store,
            front_app=None,
            pause_wait=self._wait_if_paused,
            config=BrainConfig(
                max_turns=max(cfg.turns_for("drive"), 40),
                max_seconds=max(cfg.max_seconds, 300.0),
                max_tokens=budget.max_tokens,
                frames_per_turn=cfg.frames_per_turn,
                app_response_timeout_s=min(cfg.app_response_timeout_s, 0.25),
                coordinate_space=cfg.coordinate_space,
                language=cfg.stt_language,
                dry_run=False,
                show_events=False,
                platform="windows",
                draw=False,
                app_client=False,
                win_open=True,
                compact=budget.compact_prompt,
            ),
        )

        # Suppress user-input takeover when clicking inside our own Pill (e.g. Allow/Deny/Stop)
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        GA_ROOT = 2

        def _pointer_on_pill() -> bool:
            pill_hwnd = self.own_hwnd_getter()
            orb_hwnd = self.orb_hwnd_getter() if self.orb_hwnd_getter else None
            own_hwnds = {int(h) for h in (pill_hwnd, orb_hwnd) if h}
            if not own_hwnds:
                return False
            pt = wintypes.POINT()
            if not user32.GetCursorPos(ctypes.byref(pt)):
                return False
            h = user32.WindowFromPoint(pt)
            if not h:
                return False
            root = user32.GetAncestor(h, GA_ROOT) or h
            return int(root) in own_hwnds

        def on_user_input(kind: str, keycode: int | None = None, at: float | None = None) -> None:
            # While paused, let the user use their mouse and keyboard freely until Resume.
            if not self._unpaused.is_set():
                return
            # Ignore passive mouse movement/jitter so slight cursor motion never cancels a running batch.
            if kind == "mouse_move":
                return
            if kind in ("mouse_down", "scroll") and _pointer_on_pill():
                return
            if kind == "key_down":
                pill_hwnd = self.own_hwnd_getter()
                orb_hwnd = self.orb_hwnd_getter() if self.orb_hwnd_getter else None
                fg = user32.GetForegroundWindow()
                if fg and int(fg) in {int(h) for h in (pill_hwnd, orb_hwnd) if h}:
                    return
            ts = time.monotonic() if at is None else at
            loop.call_soon_threadsafe(brain.interrupt, f"user {kind}", keycode, ts)

        monitor = UserInputMonitor(
            killswitch,
            on_user_input=on_user_input,
            on_kill=lambda: loop.call_soon_threadsafe(
                self._emit, "status", state="stopped", text="Esc pressed twice — stopped"
            ),
        ).start()
        brain.user_idle = monitor.idle_for
        if monitor.error:
            monitor.stop()
            capturer.stop()
            tasks.close()
            tele.close()
            await aclose_all()
            self._emit("done", status="error", message=f"Input monitor failed: {monitor.error}")
            return

        executor.user_event_count = lambda: brain.takeovers

        try:
            # Wait briefly for the first captured frame
            deadline = time.monotonic() + 3.0
            while ring.newest() is None and time.monotonic() < deadline:
                await asyncio.sleep(0.03)

            self._emit("status", state="working", text="Thinking...")
            result = await brain.run(text)
            parts = []
            for s in brain.said:
                if s and s not in parts:
                    parts.append(s)
            if result.summary and result.summary not in parts:
                parts.append(result.summary)
            if result.stuck_reason and result.stuck_reason not in parts:
                parts.append(result.stuck_reason)
            if result.error and result.error not in parts:
                parts.append(result.error)
            if not parts:
                parts.append(result.status)
            msg = "\n".join(parts)
            self._emit("done", status=result.status, message=msg)
        finally:
            try:
                executor.release_all()
            except Exception:
                pass
            if uia_service is not None:
                uia_service.close()
            monitor.stop()
            capturer.stop()
            tasks.close()
            tele.close()
            await aclose_all()


class AlwaysFlowPillApp:
    """AlwaysFlow sleek compact Pill UI + clickable breathing Working Orb."""

    WIDTH = 560
    BASE_HEIGHT = 72
    EXPANDED_HEIGHT = 114
    MAX_OUTPUT_HEIGHT = 240
    MODELS = (
        ("Gemini 3F", "openrouter:google/gemini-3-flash-preview"),
        ("Gemma 4 Free", "openrouter:google/gemma-4-31b-it:free"),
        ("Sonnet 4.6", "openrouter:anthropic/claude-sonnet-4.6"),
        ("Haiku 5.5", "openrouter:anthropic/claude-haiku-5.5"),
    )

    def __init__(self, cfg: Config, *, token_saver: bool = True) -> None:
        ensure_dpi_aware()
        self.cfg = cfg
        self._token_saver = bool(token_saver)
        self.ui_queue: queue.Queue = queue.Queue()
        self.overlay = WindowsArrowOverlay().start()
        self.orb = WindowsWorkingOrb(on_click=lambda: self.ui_queue.put(("orb_clicked", {}))).start()
        self.win_speech = WindowsSpeechRecognizer()
        self.history: list[str] = []
        self.history_idx = -1
        self._last_external_hwnd: int | None = None
        self._recording = False
        self._rec_stop: threading.Event | None = None
        self._rec_thread: threading.Thread | None = None
        self._confirm_event: threading.Event | None = None
        self._confirm_answer = False
        self._drag_x = 0
        self._drag_y = 0
        self._hwnd: int | None = None
        self._hotkey_stop = threading.Event()
        self._mini_mode = False
        self._orb_mode = False
        self._orb_has_custom_pos = False
        self._pending_task_text: str | None = None
        self._saved_geometry: tuple[int, int, int, int] | None = None
        self._pill_logo_tk = None
        self._quota: QuotaStatus | None = None
        self._rate_pct: float = 100.0
        self._rate_color: str = "#22c55e"

        self.root = tk.Tk()
        self.root.title("AlwaysFlow")
        ico = alwaysflow_asset("alwaysflow.ico")
        if ico is not None:
            try:
                self.root.iconbitmap(default=str(ico))
            except Exception:
                pass
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg="#0f172a")
        self.root.protocol("WM_DELETE_WINDOW", self._on_close_requested)

        self.runner = PillSessionRunner(
            cfg=self.cfg,
            overlay=self.overlay,
            ui_queue=self.ui_queue,
            own_hwnd_getter=lambda: self._hwnd,
            confirm_fn=self._ask_confirm_async,
            pill_rect_getter=self._pill_rect,
            orb_hwnd_getter=lambda: self.orb.hwnd,
            token_saver_getter=lambda: self._token_saver,
        )
        self.dashboard = AlwaysFlowDashboard(
            self.root,
            self.cfg,
            token_saver_getter=lambda: self._token_saver,
            on_toggle_token_saver=self._set_token_saver,
            on_select_model=self._set_model,
            confirmations_getter=lambda: bool(self.cfg.confirmations),
            on_toggle_confirmations=self._set_confirmations,
        )

        self._build_ui()
        self._position_bottom_center(self.BASE_HEIGHT)
        self.root.update_idletasks()
        self._init_win32_window()
        self._start_hotkey_listener()

        # Pre-warm Windows speech engine in background so first mic click is instant
        threading.Thread(target=self._warmup_speech, daemon=True).start()

        self.root.after(40, self._poll_ui_queue)
        self.root.after(200, self._track_foreground_window)
        self.root.after(250, self._refresh_quota_async)

    def _warmup_speech(self) -> None:
        try:
            self.win_speech.warmup()
        except Exception:
            pass

    def _build_ui(self) -> None:
        self.outer = tk.Frame(
            self.root,
            bg="#0f172a",
            highlightthickness=1,
            highlightbackground="#334155",
        )
        self.outer.pack(fill="both", expand=True)

        # Top pill row
        self.top_row = tk.Frame(self.outer, bg="#0f172a", height=self.BASE_HEIGHT - 2)
        self.top_row.pack(fill="x", padx=10, pady=(6, 4))

        # Drag grip + AlwaysFlow mascot badge + status dot
        self.grip = tk.Label(
            self.top_row,
            text="⋮⋮",
            fg="#64748b",
            bg="#0f172a",
            font=("Segoe UI", 11, "bold"),
            cursor="fleur",
            padx=2,
        )
        self.grip.pack(side="left")
        self.grip.bind("<ButtonPress-1>", self._start_drag)
        self.grip.bind("<B1-Motion>", self._on_drag)

        logo_png = alwaysflow_asset("alwaysflow_logo.png")
        if logo_png is not None:
            try:
                pil_logo = Image.open(logo_png).convert("RGBA").resize((28, 28), Image.Resampling.LANCZOS)
                self._pill_logo_tk = ImageTk.PhotoImage(pil_logo)
            except Exception:
                self._pill_logo_tk = None
        self.logo_btn = tk.Label(
            self.top_row,
            image=self._pill_logo_tk if self._pill_logo_tk is not None else None,
            text="" if self._pill_logo_tk is not None else "⚡",
            fg="#38bdf8",
            bg="#0f172a",
            font=("Segoe UI Emoji", 12),
            cursor="hand2",
            padx=2,
        )
        self.logo_btn.pack(side="left", padx=(2, 2))
        self.logo_btn.bind("<Button-1>", self._on_logo_click)

        self.dot = tk.Label(
            self.top_row,
            text="●",
            fg="#22c55e",
            bg="#0f172a",
            font=("Segoe UI", 10),
            padx=3,
        )
        self.dot.pack(side="left")
        self.dot.bind("<ButtonPress-1>", self._start_drag)
        self.dot.bind("<B1-Motion>", self._on_drag)

        # Input entry box
        self.entry_var = tk.StringVar()
        self.entry_frame = tk.Frame(
            self.top_row,
            bg="#1e293b",
            highlightthickness=1,
            highlightbackground="#334155",
        )
        self.entry_frame.pack(side="left", fill="x", expand=True, padx=(4, 8), ipady=4)

        self.entry = tk.Entry(
            self.entry_frame,
            textvariable=self.entry_var,
            bg="#1e293b",
            fg="#f8fafc",
            insertbackground="#22c55e",
            relief="flat",
            font=("Segoe UI", 10),
            bd=0,
        )
        self.entry.pack(fill="x", expand=True, padx=8)
        self.entry.bind("<Return>", self._on_submit)
        self.entry.bind("<Up>", self._on_history_up)
        self.entry.bind("<Down>", self._on_history_down)
        self.entry.bind("<Escape>", self._on_escape)

        # Placeholder handling
        self._placeholder = "Ask AlwaysFlow · press Enter to run"
        self._has_placeholder = False
        self._show_placeholder()
        self.entry.bind("<FocusIn>", self._clear_placeholder)
        self.entry.bind("<FocusOut>", self._restore_placeholder)

        # Model selector cycle button (preserves any custom configured model)
        self._models: list[tuple[str, str]] = list(self.MODELS)
        if not any(spec == self.cfg.provider for _, spec in self._models):
            short = self.cfg.provider.split("/")[-1].split(":")[-1][:12] or "Custom"
            self._models.insert(0, (short, self.cfg.provider))
        self._model_idx = next(
            (i for i, (_, spec) in enumerate(self._models) if spec == self.cfg.provider),
            0,
        )
        cur_model_label = self._models[self._model_idx][0]
        self.model_btn = tk.Button(
            self.top_row,
            text=cur_model_label,
            command=self._cycle_model,
            bg="#1e293b",
            fg="#93c5fd",
            activebackground="#334155",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            font=("Segoe UI", 8, "bold"),
            padx=7,
            cursor="hand2",
        )
        self.model_btn.pack(side="left", padx=(0, 4), ipady=4)

        # API & Token Dashboard button (holds Eco Token Saver, Auto/Ask, Free/Paid models)
        self.dash_btn = tk.Button(
            self.top_row,
            text="Dash",
            command=self._open_dashboard,
            bg="#1e293b",
            fg="#a78bfa",
            activebackground="#334155",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            font=("Segoe UI", 8, "bold"),
            padx=7,
            cursor="hand2",
        )
        self.dash_btn.pack(side="left", padx=(0, 4), ipady=4)

        # Mic button (speech auto-submits cleanly)
        self.mic_btn = tk.Button(
            self.top_row,
            text="🎤",
            command=self._toggle_mic,
            bg="#1e293b",
            fg="#e2e8f0",
            activebackground="#334155",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            font=("Segoe UI Emoji", 10),
            width=3,
            cursor="hand2",
        )
        self.mic_btn.pack(side="left", padx=(0, 4), ipady=3)

        # Pause / Resume button (only visible while expanded during a running task)
        self.pause_btn = tk.Button(
            self.top_row,
            text="Pause",
            command=self._toggle_pause,
            bg="#f59e0b",
            fg="#1e293b",
            activebackground="#d97706",
            activeforeground="#1e293b",
            relief="flat",
            bd=0,
            font=("Segoe UI", 8, "bold"),
            padx=8,
            cursor="hand2",
        )

        # Stop button (only visible while expanded during a running task — no Run button needed!)
        self.action_btn = tk.Button(
            self.top_row,
            text="Stop",
            command=self._on_action_btn,
            bg="#ef4444",
            fg="#ffffff",
            activebackground="#dc2626",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            font=("Segoe UI", 8, "bold"),
            padx=8,
            cursor="hand2",
        )

        # Close button (protected against self-clicks and accidental close while running)
        self.close_btn = tk.Button(
            self.top_row,
            text="✕",
            command=self._on_close_requested,
            bg="#0f172a",
            fg="#64748b",
            activebackground="#1e293b",
            activeforeground="#f8fafc",
            relief="flat",
            bd=0,
            font=("Segoe UI", 9, "bold"),
            width=2,
            cursor="hand2",
        )
        self.close_btn.pack(side="left", ipady=3)

        # Compact rate-limit & quota progress bar row
        self.quota_row = tk.Frame(self.outer, bg="#0f172a")
        self.quota_row.pack(fill="x", padx=12, pady=(0, 5))

        q_text_row = tk.Frame(self.quota_row, bg="#0f172a")
        q_text_row.pack(fill="x", pady=(0, 2))
        self.rate_lbl = tk.Label(
            q_text_row,
            text="Checking OpenRouter rate...",
            fg="#94a3b8",
            bg="#0f172a",
            font=("Segoe UI", 7),
            anchor="w",
        )
        self.rate_lbl.pack(side="left")
        self.rate_pct_lbl = tk.Label(
            q_text_row,
            text="",
            fg="#22c55e",
            bg="#0f172a",
            font=("Segoe UI", 7, "bold"),
            anchor="e",
        )
        self.rate_pct_lbl.pack(side="right")

        self.rate_canvas = tk.Canvas(
            self.quota_row,
            height=4,
            bg="#1e293b",
            highlightthickness=0,
            bd=0,
        )
        self.rate_canvas.pack(fill="x")
        self.rate_canvas.bind("<Configure>", lambda _e: self._draw_rate_bar(self._rate_pct, self._rate_color))

        # Bottom expandable status / confirm / full-answer row (hidden when idle & empty)
        self.status_row = tk.Frame(self.outer, bg="#0f172a")
        self.output_text = tk.Text(
            self.status_row,
            bg="#0f172a",
            fg="#e2e8f0",
            relief="flat",
            bd=0,
            highlightthickness=0,
            font=("Segoe UI", 9),
            wrap="word",
            height=2,
            state="disabled",
            cursor="arrow",
        )
        self.output_text.pack(side="left", fill="both", expand=True, padx=(14, 6), pady=(0, 2))
        self.output_text.bind("<MouseWheel>", self._on_output_wheel)

        self.output_scroll = tk.Scrollbar(self.status_row, command=self.output_text.yview)
        self.output_text.configure(yscrollcommand=self.output_scroll.set)

        self.output_actions = tk.Frame(self.status_row, bg="#0f172a")
        self.output_actions.pack(side="right", anchor="n", padx=(0, 10))

        self.copy_btn = tk.Button(
            self.output_actions,
            text="Copy",
            command=self._copy_output,
            bg="#1e293b",
            fg="#cbd5e1",
            activebackground="#334155",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            font=("Segoe UI", 8),
            padx=8,
            cursor="hand2",
        )
        self.hide_out_btn = tk.Button(
            self.output_actions,
            text="−",
            command=lambda: self._set_expanded(False),
            bg="#1e293b",
            fg="#94a3b8",
            activebackground="#334155",
            activeforeground="#ffffff",
            relief="flat",
            bd=0,
            font=("Segoe UI", 8, "bold"),
            padx=6,
            cursor="hand2",
        )

        self.confirm_frame = tk.Frame(self.output_actions, bg="#0f172a")
        self.allow_btn = tk.Button(
            self.confirm_frame,
            text="Allow",
            command=lambda: self._answer_confirm(True),
            bg="#22c55e",
            fg="#052e16",
            relief="flat",
            bd=0,
            font=("Segoe UI", 8, "bold"),
            padx=10,
            cursor="hand2",
        )
        self.allow_btn.pack(side="left", padx=(0, 4), ipady=2)

        self.deny_btn = tk.Button(
            self.confirm_frame,
            text="Deny",
            command=lambda: self._answer_confirm(False),
            bg="#ef4444",
            fg="#ffffff",
            relief="flat",
            bd=0,
            font=("Segoe UI", 8, "bold"),
            padx=10,
            cursor="hand2",
        )
        self.deny_btn.pack(side="left", ipady=2)
        self._last_output_message = ""

    def _show_placeholder(self) -> None:
        if not self.entry_var.get():
            self._has_placeholder = True
            self.entry.configure(fg="#64748b")
            self.entry_var.set(self._placeholder)

    def _clear_placeholder(self, _event=None) -> None:
        if self._has_placeholder:
            self._has_placeholder = False
            self.entry_var.set("")
            self.entry.configure(fg="#f8fafc")

    def _restore_placeholder(self, _event=None) -> None:
        if not self.entry_var.get():
            self._show_placeholder()

    def _current_text(self) -> str:
        if self._has_placeholder:
            return ""
        return self.entry_var.get().strip()

    def _position_bottom_center(self, height: int) -> None:
        left, top, right, bottom = _work_area()
        w = self.WIDTH
        x = left + max(0, ((right - left) - w) // 2)
        y = bottom - height - 16
        self.root.geometry(f"{w}x{height}+{x}+{y}")

    def _apply_rounded_region(self, height: int, width: int | None = None) -> None:
        if not self._hwnd:
            return
        w = width or self.WIDTH
        gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        rgn = gdi32.CreateRoundRectRgn(0, 0, w + 1, height + 1, 24, 24)
        user32.SetWindowRgn(self._hwnd, rgn, True)

    def _pill_rect(self) -> tuple[int, int, int, int] | None:
        if self._orb_mode:
            return self.orb.rect()
        try:
            x = int(self.root.winfo_rootx())
            y = int(self.root.winfo_rooty())
            w = int(self.root.winfo_width())
            h = int(self.root.winfo_height())
            if w > 0 and h > 0:
                return (x, y, x + w, y + h)
        except Exception:
            pass
        return None

    def _init_win32_window(self) -> None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        # winfo_id() for overrideredirect Tk is the top-level HWND itself (or child of wrapper)
        hwnd = int(self.root.wm_frame(), 16) if self.root.wm_frame() != "0x0" else self.root.winfo_id()
        self._hwnd = hwnd
        # Hide from Alt+Tab / taskbar clutter as a floating tool window
        ex = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, ex | WS_EX_TOOLWINDOW)
        self._apply_rounded_region(self.BASE_HEIGHT)

    def _on_output_wheel(self, event) -> str:
        delta = getattr(event, "delta", 0)
        if delta:
            step = -1 if delta > 0 else 1
            self.output_text.yview_scroll(step * 2, "units")
        return "break"

    def _copy_output(self) -> None:
        if not self._last_output_message:
            return
        self.root.clipboard_clear()
        self.root.clipboard_append(self._last_output_message)
        self.copy_btn.configure(text="Copied!")
        self.root.after(1200, lambda: self.copy_btn.configure(text="Copy"))

    def _estimate_lines(self, message: str, chars_per_line: int = 72) -> int:
        total = 0
        for line in (message or "").splitlines() or [""]:
            total += max(1, (len(line) + chars_per_line - 1) // chars_per_line)
        return max(1, total)

    def _write_output(self, message: str) -> None:
        self._last_output_message = message
        self.output_text.configure(state="normal")
        self.output_text.delete("1.0", "end")
        self.output_text.insert("1.0", message)
        self.output_text.configure(state="disabled")

    def _set_expanded(self, show: bool, message: str = "", show_confirm: bool = False) -> None:
        if self._mini_mode:
            if message:
                self._last_output_message = message
            return
        if show:
            self._write_output(message)

            if show_confirm:
                self.copy_btn.pack_forget()
                self.hide_out_btn.pack_forget()
                self.confirm_frame.pack(side="right")
                chars_per_line = 58
            else:
                self.confirm_frame.pack_forget()
                self.hide_out_btn.pack(side="right", padx=(4, 0), ipady=2)
                self.copy_btn.pack(side="right", ipady=2)
                chars_per_line = 68

            lines = self._estimate_lines(message, chars_per_line=chars_per_line)
            vis_lines = min(9, lines)
            self.output_text.configure(height=vis_lines)
            if lines > 9:
                self.output_scroll.pack(side="right", fill="y", pady=(0, 4))
            else:
                self.output_scroll.pack_forget()

            new_h = min(self.MAX_OUTPUT_HEIGHT, self.BASE_HEIGHT + 16 + vis_lines * 18)
            self.status_row.pack(fill="both", expand=True, pady=(0, 8))
            cur_x = self.root.winfo_x()
            cur_y = self.root.winfo_y()
            old_h = self.root.winfo_height()
            delta = new_h - old_h
            self.root.geometry(f"{self.WIDTH}x{new_h}+{cur_x}+{max(0, cur_y - delta)}")
            self._apply_rounded_region(new_h)
        else:
            self.confirm_frame.pack_forget()
            self.output_scroll.pack_forget()
            self.status_row.pack_forget()
            cur_x = self.root.winfo_x()
            cur_y = self.root.winfo_y()
            old_h = self.root.winfo_height()
            delta = old_h - self.BASE_HEIGHT
            self.root.geometry(f"{self.WIDTH}x{self.BASE_HEIGHT}+{cur_x}+{cur_y + delta}")
            self._apply_rounded_region(self.BASE_HEIGHT)

    def _start_drag(self, event) -> None:
        self._drag_x = event.x_root - self.root.winfo_x()
        self._drag_y = event.y_root - self.root.winfo_y()

    def _on_drag(self, event) -> None:
        nx = event.x_root - self._drag_x
        ny = event.y_root - self._drag_y
        self.root.geometry(f"+{nx}+{ny}")

    def _track_foreground_window(self) -> None:
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            fg = user32.GetForegroundWindow()
            orb_hwnd = self.orb.hwnd
            own_hwnds = {int(h) for h in (self._hwnd, orb_hwnd) if h}
            if fg and int(fg) not in own_hwnds:
                self._last_external_hwnd = int(fg)
        except Exception:
            pass
        self.root.after(200, self._track_foreground_window)

    def _on_logo_click(self, _event=None) -> None:
        if not self._orb_mode:
            self._enter_orb_mode()

    def _enter_orb_mode(self) -> None:
        if self._orb_mode:
            return
        self._orb_mode = True
        if self._orb_has_custom_pos:
            ox, oy = self.orb.position()
        else:
            left, top, right, bottom = _work_area()
            ox = right - ORB_SIZE - 24
            oy = bottom - ORB_SIZE - 24
        self.orb.set_paused(not self.runner.is_running or self.runner.is_paused)
        self.orb.show_at(ox, oy)
        try:
            self.root.withdraw()
        except Exception:
            pass

    def _exit_orb_mode(self) -> None:
        if not self._orb_mode:
            return
        self._orb_has_custom_pos = True
        self._orb_mode = False
        ox, oy = self.orb.position()
        self.orb.hide()
        try:
            self.root.deiconify()
            self.root.lift()
            self.root.attributes("-topmost", True)
            self.root.update_idletasks()
            h = max(self.BASE_HEIGHT, self.root.winfo_height() or self.BASE_HEIGHT)
            left, top, right, bottom = _work_area()
            px = min(right - self.WIDTH - 16, max(left + 16, ox + ORB_SIZE - self.WIDTH))
            py = min(bottom - h - 16, max(top + 16, oy + (ORB_SIZE - h) // 2))
            self.root.geometry(f"{self.WIDTH}x{h}+{px}+{py}")
            self._apply_rounded_region(h)
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            if self._hwnd:
                user32.SetForegroundWindow(self._hwnd)
            self.entry.focus_force()
            self.root.after(25, lambda: (self.entry.focus_force() if not self._orb_mode else None))
        except Exception:
            pass

    def _start_hotkey_listener(self) -> None:
        def hotkey_loop() -> None:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            user32.RegisterHotKey(None, HOTKEY_SPEAK_ID, MOD_CONTROL | MOD_SHIFT, VK_SPACE)
            user32.RegisterHotKey(None, HOTKEY_PAUSE_ID, MOD_CONTROL | MOD_SHIFT, VK_P)
            msg = wintypes.MSG()
            try:
                while not self._hotkey_stop.is_set():
                    while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
                        if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_SPEAK_ID:
                            self.ui_queue.put(("hotkey_speak", {}))
                        elif msg.message == WM_HOTKEY and msg.wParam == HOTKEY_PAUSE_ID:
                            self.ui_queue.put(("hotkey_pause", {}))
                    time.sleep(0.05)
            finally:
                user32.UnregisterHotKey(None, HOTKEY_SPEAK_ID)
                user32.UnregisterHotKey(None, HOTKEY_PAUSE_ID)

        threading.Thread(target=hotkey_loop, name="alwaysflow-pill-hotkey", daemon=True).start()

    def _on_history_up(self, _event=None):
        if not self.history:
            return "break"
        if self.history_idx < len(self.history) - 1:
            self.history_idx += 1
        self._clear_placeholder()
        self.entry_var.set(self.history[-(self.history_idx + 1)])
        self.entry.icursor("end")
        return "break"

    def _on_history_down(self, _event=None):
        if self.history_idx > 0:
            self.history_idx -= 1
            self.entry_var.set(self.history[-(self.history_idx + 1)])
        else:
            self.history_idx = -1
            self.entry_var.set("")
        self.entry.icursor("end")
        return "break"

    def _on_escape(self, _event=None) -> None:
        if self.runner.is_running:
            self.runner.stop()
        elif self._recording:
            self._stop_mic()
        else:
            self.entry_var.set("")

    def _on_action_btn(self) -> None:
        if self.runner.is_running:
            self.runner.stop()
            self._set_state("stopped", "Stopping...")
        else:
            self._on_submit()

    def _on_submit(self, _event=None) -> None:
        if self._recording:
            self._stop_mic()
            return
        text = self._current_text()
        if not text:
            return
        self.history.append(text)
        self.history_idx = -1
        self.entry_var.set("")
        self._restore_placeholder()
        if self.runner.is_running:
            self._pending_task_text = text
            self.runner.stop()
            self._set_state("stopped", "Switching to new task...")
            return
        self._run_text_task(text)

    def _toggle_pause(self) -> None:
        if not self.runner.is_running:
            return
        if self.runner.is_paused:
            if self._last_external_hwnd:
                try:
                    user32 = ctypes.WinDLL("user32", use_last_error=True)
                    if user32.IsWindow(self._last_external_hwnd):
                        user32.SetForegroundWindow(self._last_external_hwnd)
                except Exception:
                    pass
            self.runner.resume()
        else:
            self.runner.pause()

    def _toggle_mini(self) -> None:
        self._enter_orb_mode()

    def _on_close_requested(self) -> None:
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            if int(user32.GetMessageExtraInfo()) == OUR_TAG:
                return
        except Exception:
            pass
        if self.runner.is_running:
            self._set_state("warn", "Task running — click Pause or Stop before closing (or — to minimize).")
            return
        self.quit()

    def _run_text_task(self, text: str) -> None:
        self._set_state("working", f"Running: {text}")
        self.pause_btn.configure(text="Pause", bg="#f59e0b", fg="#1e293b", activebackground="#d97706")
        self.pause_btn.pack(side="left", padx=(0, 4), ipady=4, before=self.close_btn)
        self.action_btn.pack(side="left", padx=(0, 4), ipady=4, before=self.close_btn)
        self._enter_orb_mode()
        self.orb.set_paused(False)
        self.runner.start_task(text, self._last_external_hwnd)

    def _open_dashboard(self) -> None:
        self.dashboard.show()

    def _set_token_saver(self, enabled: bool) -> None:
        self._token_saver = bool(enabled)
        save_alwaysflow_prefs({"token_saver": self._token_saver})
        budget = get_token_budget(self._token_saver, self.cfg)
        self._set_state(
            "ready",
            f"Token Saver {'ON' if self._token_saver else 'OFF'} ({budget.max_edge}px · max {budget.element_limit} UIA els · prompt cache)",
        )
        self.dashboard.refresh()

    def _set_confirmations(self, enabled: bool) -> None:
        self.cfg.confirmations = bool(enabled)
        save_alwaysflow_prefs({"confirmations": self.cfg.confirmations})
        self.dashboard.refresh()

    def _set_model(self, spec: str) -> None:
        if self.runner.is_running or not spec:
            return
        self.cfg.provider = spec
        save_alwaysflow_prefs({"provider": spec})
        self._set_model_badge(spec)
        info = describe_model_api(spec, self.cfg)
        self._set_state("ready", f"Model: {spec}  [{info.vendor_name} · {info.tier}]")
        self._apply_quota_ui()
        self._refresh_quota_async()
        self.dashboard.refresh()

    def _set_model_badge(self, spec: str) -> None:
        if not any(s == spec for _, s in self._models):
            short = spec.split("/")[-1].split(":")[-1][:12] or "Custom"
            self._models.insert(0, (short, spec))
        self._model_idx = next((i for i, (_, s) in enumerate(self._models) if s == spec), 0)
        self.model_btn.configure(text=self._models[self._model_idx][0])

    def _draw_rate_bar(self, pct: float, color: str) -> None:
        self._rate_pct = max(0.0, min(100.0, float(pct)))
        self._rate_color = color
        try:
            w = self.rate_canvas.winfo_width()
            if w <= 2:
                w = self.WIDTH - 24
            h = max(4, self.rate_canvas.winfo_height() or 4)
            self.rate_canvas.delete("all")
            self.rate_canvas.create_rectangle(0, 0, w, h, fill="#1e293b", outline="")
            fill_w = int(round(w * (self._rate_pct / 100.0)))
            if fill_w > 0:
                self.rate_canvas.create_rectangle(0, 0, fill_w, h, fill=color, outline="")
        except Exception:
            pass

    def _apply_quota_ui(self) -> None:
        q = self._quota
        spec = self.cfg.provider
        if q is None:
            info = describe_model_api(spec, self.cfg)
            self.rate_lbl.configure(text=f"{info.vendor_name} · {info.tier} · 429 Auto-Failover ON")
            self.rate_pct_lbl.configure(text="—", fg="#94a3b8")
            self._draw_rate_bar(100.0 if info.key_ready else 0.0, "#38bdf8" if info.key_ready else "#ef4444")
            return
        pct, short, _detail = q.summary_for(spec)
        if pct >= 50.0:
            col = "#22c55e"
        elif pct >= 20.0:
            col = "#f59e0b"
        else:
            col = "#ef4444"
        self.rate_lbl.configure(text=f"{short}  ·  429 Failover ON")
        self.rate_pct_lbl.configure(text=f"{pct:.0f}%", fg=col)
        self._draw_rate_bar(pct, col)

    def _refresh_quota_async(self) -> None:
        def worker() -> None:
            q = fetch_openrouter_quota(
                self.cfg.api_key("openrouter"),
                self.cfg.base_url("openrouter") or "https://openrouter.ai/api/v1",
            )
            if q is not None:
                self.ui_queue.put(("quota", {"quota": q}))

        threading.Thread(target=worker, daemon=True).start()

    def _cycle_model(self) -> None:
        if self.runner.is_running:
            return
        self._model_idx = (self._model_idx + 1) % len(self._models)
        _, spec = self._models[self._model_idx]
        self._set_model(spec)

    def _toggle_auto_confirm(self) -> None:
        self._set_confirmations(not self.cfg.confirmations)

    def _toggle_mic(self) -> None:
        if self.runner.is_running:
            return
        if self._recording:
            self._stop_mic()
        else:
            self._start_mic()

    def _start_mic(self) -> None:
        if self._recording or self.runner.is_running:
            return
        self._recording = True
        self._rec_stop = threading.Event()
        self.mic_btn.configure(bg="#0ea5e9", fg="#ffffff")
        self._set_state("listening", "Listening... speak now (click mic or pause when done)")
        self._rec_thread = threading.Thread(target=self._record_and_transcribe, daemon=True)
        self._rec_thread.start()

    def _stop_mic(self) -> None:
        if self._rec_stop is not None:
            self._rec_stop.set()

    def _record_and_transcribe(self) -> None:
        assert self._rec_stop is not None
        try:
            pcm, rate = record_microphone(
                self._rec_stop,
                on_level=lambda lvl: self.ui_queue.put(("mic_level", {"level": lvl})),
            )
            self.ui_queue.put(("status", {"state": "working", "text": "Transcribing speech..."}))
            text = self._transcribe(pcm, rate)
            self.ui_queue.put(("voice_result", {"text": text}))
        except Exception as exc:
            self.ui_queue.put(("voice_error", {"error": str(exc)}))

    def _transcribe(self, pcm: bytes, rate: int) -> str:
        if not pcm:
            return ""
        try:
            stt = make_stt(self.cfg.stt, self.cfg)
            if not stt_missing_key(stt):
                return asyncio.run(stt.transcribe(pcm, rate))
        except Exception:
            pass
        return self.win_speech.transcribe_pcm(pcm, rate)

    async def _ask_confirm_async(self, cmd: Command, verdict) -> bool:
        ev = threading.Event()
        self._confirm_event = ev
        self._confirm_answer = False
        reason = getattr(verdict, "reason", "Confirm action")
        self.ui_queue.put(("confirm", {"text": f"Allow {cmd.as_written}? ({reason})"}))
        while not ev.is_set():
            if self.runner._killswitch and self.runner._killswitch.stopped:
                return False
            await asyncio.sleep(0.05)
        return self._confirm_answer

    def _answer_confirm(self, allow: bool) -> None:
        self._confirm_answer = allow
        if allow and self._last_external_hwnd:
            try:
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                if user32.IsWindow(self._last_external_hwnd):
                    user32.SetForegroundWindow(self._last_external_hwnd)
            except Exception:
                pass
        if self._confirm_event is not None:
            self._confirm_event.set()
        self._set_state("working", "Allowed — continuing..." if allow else "Denied — skipping...")

    def _set_state(self, state: str, message: str = "") -> None:
        colors = {
            "ready": "#22c55e",
            "listening": "#06b6d4",
            "working": "#f59e0b",
            "acting": "#22c55e",
            "ask": "#f59e0b",
            "warn": "#f59e0b",
            "stopped": "#ef4444",
            "error": "#ef4444",
        }
        self.dot.configure(fg=colors.get(state, "#22c55e"))
        if message:
            self._set_expanded(True, message, show_confirm=(state == "ask"))
        elif state == "ready":
            self._set_expanded(False)

    def _poll_ui_queue(self) -> None:
        while True:
            try:
                kind, payload = self.ui_queue.get_nowait()
            except queue.Empty:
                break
            if kind == "orb_clicked":
                if self._orb_mode:
                    self._exit_orb_mode()
            elif kind == "quota":
                q = payload.get("quota")
                if isinstance(q, QuotaStatus):
                    self._quota = q
                    self._apply_quota_ui()
                    self.dashboard.set_quota(q)
            elif kind == "failover":
                old_m = payload.get("old", "")
                new_m = payload.get("new", "")
                if new_m:
                    new_spec = f"openrouter:{new_m}"
                    self.cfg.provider = new_spec
                    self._set_model_badge(new_spec)
                    self._apply_quota_ui()
                    self._set_state("warn", f"HTTP 429 on {old_m} -> auto-switched to {new_m}")
                    self.dashboard.refresh()
            elif kind == "hotkey_speak":
                if not self.runner.is_running:
                    self._toggle_mic()
            elif kind == "hotkey_pause":
                if self.runner.is_running:
                    self._toggle_pause()
            elif kind == "paused":
                is_p = bool(payload.get("paused"))
                self.orb.set_paused(is_p)
                if is_p:
                    self.pause_btn.configure(text="Resume", bg="#22c55e", fg="#052e16", activebackground="#16a34a")
                    self._set_state("warn", "Paused — use your PC freely, click Resume (or Ctrl+Shift+P) to continue.")
                else:
                    self.pause_btn.configure(text="Pause", bg="#f59e0b", fg="#1e293b", activebackground="#d97706")
                    self._set_state("working", "Resumed — continuing...")
            elif kind == "mic_level":
                if self._recording:
                    bars = "▁▂▃▄▅▆▇█"[min(7, int(payload["level"] * 45))]
                    self.dot.configure(fg="#06b6d4")
                    self._write_output(f"Listening {bars}  (pause or click 🎤 to send)")
            elif kind == "voice_result":
                self._recording = False
                self.mic_btn.configure(bg="#1e293b", fg="#e2e8f0")
                spoken = (payload.get("text") or "").strip()
                if spoken:
                    self._clear_placeholder()
                    self.entry_var.set(spoken)
                    self.entry.focus_force()
                    self.entry.icursor("end")
                    self._set_state("ready", f'Heard: "{spoken}" — edit or press Enter to run')
                else:
                    self._set_state("ready", "Didn't catch speech — try again or type.")
            elif kind == "voice_error":
                self._recording = False
                self.mic_btn.configure(bg="#1e293b", fg="#e2e8f0")
                self._exit_orb_mode()
                self._set_state("error", f"Voice error: {payload.get('error', '')}")
            elif kind == "status":
                self._set_state(payload.get("state", "working"), payload.get("text", ""))
            elif kind == "confirm":
                self._exit_orb_mode()
                self._set_state("ask", payload.get("text", "Confirm action?"))
            elif kind == "done":
                self.orb.set_paused(False)
                self.dashboard.refresh()
                self._refresh_quota_async()
                self.pause_btn.pack_forget()
                self.action_btn.pack_forget()
                pending = self._pending_task_text
                self._pending_task_text = None
                if pending:
                    self._run_text_task(pending)
                    continue
                self._exit_orb_mode()
                status = payload.get("status", "done")
                msg = payload.get("message", "")
                if status in ("error", "stopped", "stuck", "max_turns", "timeout"):
                    st_key = "error" if status in ("error", "stopped") else "warn"
                    self._set_state(st_key, f"Stopped ({status}): {msg}" if msg else f"Stopped ({status})")
                elif status == "asked":
                    self._set_state("warn", msg or "Waiting for your answer.")
                else:
                    self._set_state("ready", f"Done: {msg}" if msg else "Done.")

        self.root.after(40, self._poll_ui_queue)

    def run(self) -> int:
        self.root.mainloop()
        return 0

    def quit(self) -> None:
        self._hotkey_stop.set()
        if self._rec_stop is not None:
            self._rec_stop.set()
        self.runner.stop()
        self.orb.stop()
        self.overlay.stop()
        self.win_speech.close()
        self.root.destroy()


def run_pill(cfg: Config | None = None) -> int:
    if sys.platform != "win32":
        print("error: alwaysflow pill is currently Windows-only", file=sys.stderr)
        return 2
    # Prevent duplicate overlapping Pill windows if launched twice.
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    mutex = kernel32.CreateMutexW(None, False, "Local\\AlwaysFlowPillSingleton")
    if mutex and ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        kernel32.CloseHandle(mutex)
        return 0
    try:
        load_user_env_into_process()
        cfg = cfg or load_config()
        cfg.runs_dir = _resolve_writable_runs_dir(cfg)
        prefs = load_alwaysflow_prefs()
        # Default to fast autonomous execution (no Allow/Deny popups on every click/type);
        # hard deny rules remain active. Can still be toggled via Ask/Auto in the Pill.
        if "confirmations" not in cfg.named:
            cfg.confirmations = bool(prefs["confirmations"]) if "confirmations" in prefs else False
        if "provider" not in cfg.named:
            cfg.provider = str(prefs.get("provider") or "openrouter:google/gemini-3-flash-preview")
        token_saver = bool(prefs["token_saver"]) if "token_saver" in prefs else True
        app = AlwaysFlowPillApp(cfg, token_saver=token_saver)
        return app.run()
    except Exception:
        import traceback

        log_dir = Path.home() / ".alwaysflow"
        log_dir.mkdir(parents=True, exist_ok=True)
        (log_dir / "pill.log").write_text(traceback.format_exc(), encoding="utf-8")
        raise
    finally:
        if mutex:
            kernel32.CloseHandle(mutex)
