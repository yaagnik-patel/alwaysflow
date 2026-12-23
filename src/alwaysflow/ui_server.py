"""AlwaysFlow HTTP + WebSocket backend server for the React/Tailwind Electron UI."""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import ctypes
import io
import json
import os
import queue
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path
from typing import Any

from starlette.applications import Starlette
from starlette.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route, WebSocketRoute
from starlette.websockets import WebSocket, WebSocketDisconnect

from alwaysflow._win32 import ensure_dpi_aware
from alwaysflow.act.executor import Executor
from alwaysflow.act.interrupt import UserInputMonitor
from alwaysflow.act.open_win import open_target_windows
from alwaysflow.act.win_uia import LiveWinElementStore, WinUIAService, execute_win_element_command
from alwaysflow.audio.stt import make_stt, missing_key as stt_missing_key
from alwaysflow.brain import Brain, BrainConfig, Printer
from alwaysflow.capture.backends import make_backend
from alwaysflow.capture.capturer import Capturer
from alwaysflow.capture.displays import cursor_position, pick_display
from alwaysflow.capture.gate import ChangeGate
from alwaysflow.capture.ring import FrameRing
from alwaysflow.clock import SessionClock
from alwaysflow.commands import Command
from alwaysflow.config import Config, load_config, split_spec
from alwaysflow.decide import get_decider
from alwaysflow.providers import get_provider
from alwaysflow.providers._http import aclose_all
from alwaysflow.providers.openrouter import (
    FREE_VISION_FALLBACKS,
    list_models as fetch_openrouter_models,
)
from alwaysflow.safety import KillSwitch, SafetyGate
from alwaysflow.tasks import TaskStore
from alwaysflow.telemetry import Telemetry
from alwaysflow.token_opt import (
    CURATED_MODELS,
    QuotaStatus,
    describe_model_api,
    fetch_openrouter_quota,
    get_token_budget,
    load_alwaysflow_prefs,
    save_alwaysflow_prefs,
    summarize_runs,
)
from alwaysflow.win_overlay import WindowsArrowOverlay
from alwaysflow.win_pill import (
    _TrackedWindowsBackend,
    _command_label,
    _resolve_writable_runs_dir,
    load_user_env_into_process,
)
from alwaysflow.win_speech import WindowsSpeechRecognizer, record_microphone


class AlwaysFlowBackend:
    """Thread-safe controller bridging AlwaysFlow's Python engine with WebSocket/HTTP clients."""

    def __init__(
        self,
        cfg: Config,
        *,
        token_saver: bool = True,
        auto_free: bool = False,
        onboarded: bool = False,
        exclude_pid: int | None = None,
    ) -> None:
        if sys.platform == "win32":
            ensure_dpi_aware()
        self.cfg = cfg
        self.token_saver = bool(token_saver)
        self.auto_free = bool(auto_free)
        self.onboarded = bool(onboarded)
        self._last_paid_provider: str | None = None
        self._extra_free_models: list[str] = []
        self.exclude_pids: set[int] = {os.getpid()}
        if exclude_pid:
            self.exclude_pids.add(int(exclude_pid))

        self.overlay = WindowsArrowOverlay().start() if sys.platform == "win32" else None
        self.win_speech = WindowsSpeechRecognizer() if sys.platform == "win32" else None
        if self.win_speech is not None:
            threading.Thread(target=self.win_speech.warmup, daemon=True).start()

        self._loop: asyncio.AbstractEventLoop | None = None
        self._clients: set[WebSocket] = set()
        self._state_lock = threading.Lock()
        self._ui_rect: tuple[int, int, int, int] | None = None
        self._own_hwnds: set[int] = set()
        self._last_external_hwnd: int | None = None

        self._killswitch: KillSwitch | None = None
        self._unpaused = threading.Event()
        self._unpaused.set()
        self._running = False
        self._status = "ready"
        self._status_text = ""
        self._last_message = ""
        self._pending_task: str | None = None

        self._confirm_ev: threading.Event | None = None
        self._confirm_allow = False
        self._confirm_text: str | None = None

        self._recording = False
        self._rec_stop: threading.Event | None = None
        self._quota: QuotaStatus | None = None
        self._live_pricing: dict[str, tuple[float, float, float]] = {}

        self._stop_bg = threading.Event()
        if sys.platform == "win32":
            threading.Thread(target=self._fg_tracker_loop, name="alwaysflow-fg-track", daemon=True).start()
        self.refresh_quota_async()

    def attach_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def close(self) -> None:
        self._stop_bg.set()
        self.stop_task()
        if self.overlay is not None:
            self.overlay.stop()
        if self.win_speech is not None:
            self.win_speech.close()

    def _fg_tracker_loop(self) -> None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        while not self._stop_bg.is_set():
            try:
                fg = user32.GetForegroundWindow()
                if fg:
                    pid = wintypes.DWORD()
                    user32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
                    if int(pid.value) not in self.exclude_pids and int(fg) not in self._own_hwnds:
                        self._last_external_hwnd = int(fg)
            except Exception:
                pass
            time.sleep(0.2)

    def _broadcast(self, payload: dict[str, Any]) -> None:
        loop = self._loop
        if loop is None or not self._clients:
            return
        msg = json.dumps(payload, default=str)

        async def _send() -> None:
            dead: list[WebSocket] = []
            for ws in list(self._clients):
                try:
                    await ws.send_text(msg)
                except Exception:
                    dead.append(ws)
            for ws in dead:
                self._clients.discard(ws)

        try:
            loop.call_soon_threadsafe(lambda: asyncio.create_task(_send()))
        except Exception:
            pass

    def state_snapshot(self) -> dict[str, Any]:
        info = describe_model_api(self.cfg.provider, self.cfg, live_pricing=self._live_pricing)
        dec = describe_model_api(self.cfg.decider, self.cfg, live_pricing=self._live_pricing)
        budget = get_token_budget(self.token_saver, self.cfg)
        quota_payload = None
        if self._quota is not None:
            pct, short, detail = self._quota.summary_for(self.cfg.provider)
            quota_payload = {
                "pct": pct,
                "short": short,
                "detail": detail,
                "free_used": self._quota.free_used,
                "free_limit": self._quota.free_limit,
                "free_remaining": self._quota.free_remaining,
                "limit_usd": self._quota.limit_usd,
                "limit_remaining_usd": self._quota.limit_remaining_usd,
                "usage_daily_usd": self._quota.usage_daily_usd,
            }
        else:
            quota_payload = {
                "pct": 100.0 if info.key_ready else 0.0,
                "short": f"{info.vendor_name} · {info.tier} · 429 Failover ON",
                "detail": "Fetching OpenRouter quota...",
            }
        return {
            "app": "AlwaysFlow",
            "running": self._running,
            "paused": self._running and not self._unpaused.is_set(),
            "recording": self._recording,
            "status": self._status,
            "status_text": self._status_text,
            "last_message": self._last_message,
            "confirm_text": self._confirm_text,
            "provider": self.cfg.provider,
            "token_saver": self.token_saver,
            "auto_free": self.auto_free,
            "onboarded": self.onboarded,
            "confirmations": bool(self.cfg.confirmations),
            "budget": {
                "max_edge": budget.max_edge,
                "element_limit": budget.element_limit,
                "max_tokens": budget.max_tokens,
            },
            "model_info": {
                "spec": info.spec,
                "vendor": info.vendor,
                "vendor_name": info.vendor_name,
                "model_id": info.model_id,
                "base_url": info.base_url,
                "tier": info.tier,
                "is_free": info.is_free,
                "prompt_per_m": info.prompt_per_m,
                "completion_per_m": info.completion_per_m,
                "cache_read_per_m": info.cache_read_per_m,
                "key_env": info.key_env,
                "key_ready": info.key_ready,
                "supports_cache": info.supports_cache,
            },
            "decider_info": {
                "spec": dec.spec,
                "tier": dec.tier,
                "vendor_name": dec.vendor_name,
            },
            "stt_label": self.cfg.stt or "Windows Speech (Offline FREE)",
            "quota": quota_payload,
        }

    def refresh_quota_async(self) -> None:
        def worker() -> None:
            q = fetch_openrouter_quota(
                self.cfg.api_key("openrouter"),
                self.cfg.base_url("openrouter") or "https://openrouter.ai/api/v1",
            )
            if q is not None:
                self._quota = q
                self._broadcast({"type": "state", "state": self.state_snapshot()})

        threading.Thread(target=worker, daemon=True).start()

    def set_ui_rect(self, rect: list[int] | None, hwnd: int | None = None, pid: int | None = None) -> None:
        if rect and len(rect) == 4:
            self._ui_rect = (int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3]))
        else:
            self._ui_rect = None
        if hwnd:
            self._own_hwnds.add(int(hwnd))
        if pid:
            self.exclude_pids.add(int(pid))

    def _pill_rect_getter(self) -> tuple[int, int, int, int] | None:
        return self._ui_rect

    def start_task(self, text: str) -> dict[str, Any]:
        text = text.strip()
        if not text:
            return {"ok": False, "error": "empty task"}
        with self._state_lock:
            if self._running:
                self._pending_task = text
                self.stop_task()
                self._status = "stopped"
                self._status_text = "Switching to new task..."
                self._broadcast({"type": "state", "state": self.state_snapshot()})
                return {"ok": True, "queued": True}
            self._running = True
            self._unpaused.set()
            self._status = "working"
            self._status_text = f"Running: {text}"
            self._confirm_text = None
        target_hwnd = self._last_external_hwnd
        self._broadcast({"type": "state", "state": self.state_snapshot()})
        threading.Thread(target=self._task_thread, args=(text, target_hwnd), name="alwaysflow-run", daemon=True).start()
        return {"ok": True, "queued": False}

    def stop_task(self) -> None:
        self._unpaused.set()
        if self._confirm_ev is not None:
            self._confirm_allow = False
            self._confirm_ev.set()
        if self._killswitch is not None:
            self._killswitch.trigger("stopped from AlwaysFlow")

    def pause_task(self) -> None:
        if self._running:
            self._unpaused.clear()
            self._status = "paused"
            self._status_text = "Paused — click Resume to continue"
            self._broadcast({"type": "state", "state": self.state_snapshot()})

    def resume_task(self) -> None:
        if self._running:
            if self._last_external_hwnd and sys.platform == "win32":
                try:
                    user32 = ctypes.WinDLL("user32", use_last_error=True)
                    if user32.IsWindow(self._last_external_hwnd):
                        user32.SetForegroundWindow(self._last_external_hwnd)
                except Exception:
                    pass
            self._unpaused.set()
            self._status = "working"
            self._status_text = "Resumed — continuing..."
            self._broadcast({"type": "state", "state": self.state_snapshot()})

    def answer_confirm(self, allow: bool) -> None:
        self._confirm_allow = bool(allow)
        self._confirm_text = None
        if allow and self._last_external_hwnd and sys.platform == "win32":
            try:
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                if user32.IsWindow(self._last_external_hwnd):
                    user32.SetForegroundWindow(self._last_external_hwnd)
            except Exception:
                pass
        if self._confirm_ev is not None:
            self._confirm_ev.set()
        self._status = "working"
        self._status_text = "Allowed — continuing..." if allow else "Denied — skipping..."
        self._broadcast({"type": "state", "state": self.state_snapshot()})

    def _pick_best_free_provider(self) -> str:
        for m in (*FREE_VISION_FALLBACKS, *self._extra_free_models):
            if m and m != "openrouter/free":
                return f"openrouter:{m}"
        return "openrouter:openrouter/free"

    def update_config(
        self,
        *,
        provider: str | None = None,
        token_saver: bool | None = None,
        confirmations: bool | None = None,
        auto_free: bool | None = None,
        onboarded: bool | None = None,
    ) -> dict[str, Any]:
        updates: dict[str, Any] = {}
        if onboarded is not None:
            self.onboarded = bool(onboarded)
            updates["onboarded"] = self.onboarded
        if provider is not None and provider.strip():
            self.cfg.provider = provider.strip()
            updates["provider"] = self.cfg.provider
            info = describe_model_api(self.cfg.provider, self.cfg, live_pricing=self._live_pricing)
            if info.is_free:
                if auto_free is None and self.auto_free:
                    updates["auto_free"] = True
            else:
                self._last_paid_provider = self.cfg.provider
                if auto_free is None:
                    self.auto_free = False
                    updates["auto_free"] = False
        if auto_free is not None:
            want_free = bool(auto_free)
            self.auto_free = want_free
            updates["auto_free"] = want_free
            cur_info = describe_model_api(self.cfg.provider, self.cfg, live_pricing=self._live_pricing)
            if want_free and not cur_info.is_free:
                self._last_paid_provider = self.cfg.provider
                self.cfg.provider = self._pick_best_free_provider()
                updates["provider"] = self.cfg.provider
            elif not want_free and cur_info.is_free and self._last_paid_provider:
                self.cfg.provider = self._last_paid_provider
                updates["provider"] = self.cfg.provider
        if token_saver is not None:
            self.token_saver = bool(token_saver)
            updates["token_saver"] = self.token_saver
        if confirmations is not None:
            self.cfg.confirmations = bool(confirmations)
            updates["confirmations"] = self.cfg.confirmations
        if updates:
            save_alwaysflow_prefs(updates)
        self._broadcast({"type": "state", "state": self.state_snapshot()})
        self.refresh_quota_async()
        return self.state_snapshot()

    def set_vendor_key(self, vendor: str, key: str) -> dict[str, Any]:
        """Store an API key into process env + Windows User Environment (never into project files)."""
        v = (vendor or "").strip().lower()
        k = (key or "").strip()
        allowed = {"openrouter", "openai", "anthropic", "gemini", "deepseek"}
        if v not in allowed:
            return {"ok": False, "error": f"unsupported vendor: {vendor}"}
        if not k:
            return {"ok": False, "error": "API key cannot be empty"}
        env_name = self.cfg.key_envs.get(v) or f"{v.upper()}_API_KEY"
        os.environ[env_name] = k
        if sys.platform == "win32":
            try:
                import winreg

                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as reg:
                    winreg.SetValueEx(reg, env_name, 0, winreg.REG_SZ, k)
            except Exception:
                pass
        self._broadcast({"type": "state", "state": self.state_snapshot()})
        self.refresh_quota_async()
        return {"ok": True, "env": env_name, "state": self.state_snapshot()}

    def start_mic(self) -> dict[str, Any]:
        if self._running or self._recording:
            return {"ok": False}
        self._recording = True
        self._rec_stop = threading.Event()
        self._status = "listening"
        self._status_text = "Listening... speak now"
        self._broadcast({"type": "state", "state": self.state_snapshot()})
        threading.Thread(target=self._mic_thread, daemon=True).start()
        return {"ok": True}

    def stop_mic(self) -> dict[str, Any]:
        if self._rec_stop is not None:
            self._rec_stop.set()
        return {"ok": True}

    def _mic_thread(self) -> None:
        assert self._rec_stop is not None
        try:
            pcm, rate = record_microphone(
                self._rec_stop,
                on_level=lambda lvl: self._broadcast({"type": "mic_level", "level": float(lvl)}),
            )
            self._status = "working"
            self._status_text = "Transcribing speech..."
            self._broadcast({"type": "state", "state": self.state_snapshot()})
            text = ""
            if pcm:
                try:
                    stt = make_stt(self.cfg.stt, self.cfg)
                    if not stt_missing_key(stt):
                        text = asyncio.run(stt.transcribe(pcm, rate))
                except Exception:
                    text = ""
                if not text and self.win_speech is not None:
                    text = self.win_speech.transcribe_pcm(pcm, rate)
            self._recording = False
            spoken = (text or "").strip()
            if spoken:
                self._status = "ready"
                self._status_text = f'Heard: "{spoken}" — edit or press Enter to run'
                self._last_message = ""
                self._broadcast({"type": "voice_result", "text": spoken, "state": self.state_snapshot()})
            else:
                self._status = "ready"
                self._status_text = ""
                self._last_message = "Didn't catch speech — try again or type."
                self._broadcast({"type": "state", "state": self.state_snapshot()})
        except Exception as exc:
            self._recording = False
            self._status = "error"
            self._last_message = f"Voice error: {exc}"
            self._broadcast({"type": "state", "state": self.state_snapshot()})

    async def _wait_if_paused(self) -> None:
        while not self._unpaused.is_set():
            if self._killswitch is not None and self._killswitch.stopped:
                return
            await asyncio.sleep(0.05)

    def _task_thread(self, text: str, target_hwnd: int | None) -> None:
        try:
            asyncio.run(self._run_async(text, target_hwnd))
        except Exception as exc:
            self._status = "error"
            self._last_message = f"Stopped (error): {exc}"
            self._broadcast({"type": "done", "status": "error", "message": str(exc), "state": self.state_snapshot()})
        finally:
            pending: str | None = None
            with self._state_lock:
                self._running = False
                self._killswitch = None
                pending = self._pending_task
                self._pending_task = None
            self.refresh_quota_async()
            if pending:
                self.start_task(pending)
            else:
                self._broadcast({"type": "state", "state": self.state_snapshot()})

    async def _run_async(self, text: str, target_hwnd: int | None) -> None:
        cfg = self.cfg
        clock = SessionClock()
        try:
            tele = Telemetry(cfg.runs_dir, clock)
        except OSError:
            cfg.runs_dir = _resolve_writable_runs_dir(cfg)
            tele = Telemetry(cfg.runs_dir, clock)
        printer = Printer(clock, out=io.StringIO())

        if target_hwnd and sys.platform == "win32":
            try:
                user32 = ctypes.WinDLL("user32", use_last_error=True)
                if user32.IsWindow(target_hwnd):
                    user32.SetForegroundWindow(target_hwnd)
                    await asyncio.sleep(0.08)
            except Exception:
                pass

        provider = get_provider(cfg.provider, cfg)
        if hasattr(provider, "extra_free_fallbacks"):
            provider.extra_free_fallbacks = tuple(self._extra_free_models)
        if hasattr(provider, "fallback_paid_to_free"):
            provider.fallback_paid_to_free = True
        if hasattr(provider, "on_failover"):
            def _on_failover(old_m: str, new_m: str) -> None:
                self.cfg.provider = f"openrouter:{new_m}"
                save_alwaysflow_prefs({"provider": self.cfg.provider})
                self._status = "warn"
                self._status_text = f"Auto-switched from {old_m} -> {new_m}"
                self._broadcast({"type": "failover", "old": old_m, "new": new_m, "state": self.state_snapshot()})
            provider.on_failover = _on_failover

        decider_spec = cfg.decider
        vendor, _ = split_spec(decider_spec)
        if vendor not in {"local", "heuristic", "none", "fake"} and cfg.api_key(vendor) is None:
            decider_spec = "local"
        decider = get_decider(decider_spec, cfg)

        display = pick_display(cfg.display)
        cap_backend = make_backend("mss", None)
        killswitch = KillSwitch()
        self._killswitch = killswitch
        budget = get_token_budget(self.token_saver, cfg)

        class _DummyOverlay:
            def move_to(self, *a, **kw): pass
            def touch_at(self, *a, **kw): pass
            def release_at(self, *a, **kw): pass

        backend = _TrackedWindowsBackend(self.overlay or _DummyOverlay(), pill_rect_getter=self._pill_rect_getter)
        uia_service: WinUIAService | None = None
        element_store: LiveWinElementStore | None = None
        if sys.platform == "win32":
            uia_service = WinUIAService(
                own_hwnd_getter=lambda: next(iter(self._own_hwnds), None),
                pill_rect_getter=self._pill_rect_getter,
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
                pill_rect_getter=self._pill_rect_getter,
                element_store=element_store,
            )

        def on_exec_event(_ev, cmd: Command) -> None:
            self._status = "acting"
            self._status_text = _command_label(cmd)
            self._broadcast({"type": "state", "state": self.state_snapshot()})

        def tracked_open(target: str) -> tuple[str, str]:
            r = open_target_windows(target)
            if element_store is not None:
                element_store.mark_dirty()
            return r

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
        capturer = Capturer(
            cap_backend,
            display,
            clock,
            ring,
            fps=max(float(cfg.fps), 10.0),
            max_edge=budget.max_edge,
            jpeg_quality=budget.jpeg_quality,
            gate=ChangeGate(min(cfg.change_threshold, 1.0), cfg.heartbeat_s),
            on_capture_lost=capture_lost,
        ).start()

        async def ask_confirm_async(cmd: Command, verdict) -> bool:
            ev = threading.Event()
            self._confirm_ev = ev
            self._confirm_allow = False
            reason = getattr(verdict, "reason", "Confirm action")
            self._status = "ask"
            self._confirm_text = f"Allow {cmd.as_written}? ({reason})"
            self._status_text = self._confirm_text
            self._broadcast({"type": "confirm", "text": self._confirm_text, "state": self.state_snapshot()})
            while not ev.is_set():
                if killswitch.stopped:
                    return False
                await asyncio.sleep(0.05)
            return self._confirm_allow

        gate = SafetyGate(
            decider,
            threshold=cfg.risk_threshold,
            timeout_s=cfg.risk_timeout_s,
            mode="off" if not cfg.confirmations else cfg.risk_check,
            confirm=ask_confirm_async,
            live=True,
            confirmations=cfg.confirmations,
            fast_path=cfg.risk_fast_path,
        )
        tasks = TaskStore(":memory:", session=tele.session_id)

        def safe_cursor() -> tuple[float, float]:
            cx, cy = cursor_position()
            r = self._pill_rect_getter()
            if r is not None and (r[0] - 6) <= cx <= (r[2] + 6) and (r[1] - 6) <= cy <= (r[3] + 6):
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

        user32 = ctypes.WinDLL("user32", use_last_error=True)
        GA_ROOT = 2

        def _pointer_on_own_ui() -> bool:
            pt = wintypes.POINT()
            if not user32.GetCursorPos(ctypes.byref(pt)):
                return False
            r = self._ui_rect
            if r is not None and (r[0] - 6) <= pt.x <= (r[2] + 6) and (r[1] - 6) <= pt.y <= (r[3] + 6):
                return True
            h = user32.WindowFromPoint(pt)
            if h:
                root = user32.GetAncestor(h, GA_ROOT) or h
                if int(root) in self._own_hwnds:
                    return True
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(root, ctypes.byref(pid))
                if int(pid.value) in self.exclude_pids:
                    return True
            return False

        def on_user_input(kind: str, keycode: int | None = None, at: float | None = None) -> None:
            if not self._unpaused.is_set() or kind == "mouse_move":
                return
            if kind in ("mouse_down", "scroll") and _pointer_on_own_ui():
                return
            if kind == "key_down":
                fg = user32.GetForegroundWindow()
                if fg:
                    pid = wintypes.DWORD()
                    user32.GetWindowThreadProcessId(fg, ctypes.byref(pid))
                    if int(pid.value) in self.exclude_pids or int(fg) in self._own_hwnds:
                        return
            ts = time.monotonic() if at is None else at
            loop.call_soon_threadsafe(brain.interrupt, f"user {kind}", keycode, ts)

        monitor = UserInputMonitor(
            killswitch,
            on_user_input=on_user_input,
            on_kill=lambda: None,
        ).start()
        brain.user_idle = monitor.idle_for
        if monitor.error:
            monitor.stop()
            capturer.stop()
            tasks.close()
            tele.close()
            await aclose_all()
            self._status = "error"
            self._last_message = f"Input monitor failed: {monitor.error}"
            self._broadcast({"type": "done", "status": "error", "message": self._last_message, "state": self.state_snapshot()})
            return

        executor.user_event_count = lambda: brain.takeovers
        try:
            deadline = time.monotonic() + 3.0
            while ring.newest() is None and time.monotonic() < deadline:
                await asyncio.sleep(0.03)
            self._status = "working"
            self._status_text = "Thinking..."
            self._broadcast({"type": "state", "state": self.state_snapshot()})

            result = await brain.run(text)
            parts: list[str] = []
            for s in brain.said:
                if s and s not in parts:
                    parts.append(s)
            for s in (result.summary, result.stuck_reason, result.error):
                if s and s not in parts:
                    parts.append(s)
            msg = "\n".join(parts) or result.status
            if result.status in ("error", "stopped", "stuck", "max_turns", "timeout"):
                self._status = "error" if result.status in ("error", "stopped") else "warn"
                self._last_message = f"Stopped ({result.status}): {msg}"
            else:
                self._status = "ready"
                self._last_message = f"Done: {msg}"
            self._status_text = ""
            self._broadcast({"type": "done", "status": result.status, "message": self._last_message, "state": self.state_snapshot()})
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

    def dashboard_payload(self) -> dict[str, Any]:
        summary = summarize_runs(self.cfg.runs_dir, self.cfg, live_pricing=self._live_pricing)
        models = []
        seen: set[str] = set()
        for name, spec, note in [(f"Current ({self.cfg.provider.split('/')[-1]})", self.cfg.provider, "Active")] + CURATED_MODELS:
            if spec in seen:
                continue
            seen.add(spec)
            info = describe_model_api(spec, self.cfg, live_pricing=self._live_pricing)
            models.append({
                "name": name,
                "spec": spec,
                "note": note,
                "vendor_name": info.vendor_name,
                "tier": info.tier,
                "is_free": info.is_free,
                "prompt_per_m": info.prompt_per_m,
                "completion_per_m": info.completion_per_m,
                "key_env": info.key_env,
                "key_ready": info.key_ready,
                "supports_cache": info.supports_cache,
            })
        runs = [
            {
                "session_id": r.session_id,
                "task": r.task,
                "provider": r.provider,
                "tier": r.tier,
                "turns": r.turns,
                "input_tokens": r.input_tokens,
                "output_tokens": r.output_tokens,
                "cached_tokens": r.cached_tokens,
                "saved_tokens": r.saved_tokens,
                "cost_usd": r.cost_usd,
                "status": r.status,
            }
            for r in summary["runs"]
        ]
        return {
            "state": self.state_snapshot(),
            "totals": {
                "total_runs": summary["total_runs"],
                "total_turns": summary["total_turns"],
                "input_tokens": summary["input_tokens"],
                "output_tokens": summary["output_tokens"],
                "cached_tokens": summary["cached_tokens"],
                "saved_tokens": summary["saved_tokens"],
                "total_cost_usd": summary["total_cost_usd"],
            },
            "models": models,
            "runs": runs,
        }

    async def live_catalog_payload(self) -> dict[str, Any]:
        base = self.cfg.base_url("openrouter") or "https://openrouter.ai/api/v1"
        raw = await fetch_openrouter_models(base)
        models: list[dict[str, Any]] = []
        extra_free: list[str] = []
        for m in raw:
            mid = str(m.get("id") or "")
            if not mid:
                continue
            mods = (m.get("architecture") or {}).get("input_modalities") or []
            is_vis = "image" in mods
            pr = m.get("pricing") or {}
            try:
                in_p = float(pr.get("prompt") or 0.0) * 1_000_000
                out_p = float(pr.get("completion") or 0.0) * 1_000_000
                cache_p = float(pr.get("input_cache_read") or pr.get("prompt") or 0.0) * 1_000_000
            except (TypeError, ValueError):
                in_p = out_p = cache_p = 0.0
            spec = f"openrouter:{mid}"
            self._live_pricing[spec] = (in_p, out_p, cache_p)
            self._live_pricing[mid] = (in_p, out_p, cache_p)
            if is_vis and (mid.endswith(":free") or (in_p == 0.0 and out_p == 0.0)) and mid != "openrouter/free":
                if mid not in FREE_VISION_FALLBACKS and mid not in extra_free:
                    extra_free.append(mid)
            if is_vis or mid.endswith(":free") or mid == "openrouter/free":
                info = describe_model_api(spec, self.cfg, live_pricing=self._live_pricing)
                models.append({
                    "name": str(m.get("name") or mid)[:44],
                    "spec": spec,
                    "vision": is_vis,
                    "vendor_name": info.vendor_name,
                    "tier": info.tier,
                    "is_free": info.is_free,
                    "prompt_per_m": info.prompt_per_m,
                    "completion_per_m": info.completion_per_m,
                    "key_env": info.key_env,
                    "key_ready": info.key_ready,
                    "supports_cache": info.supports_cache,
                })
        if extra_free:
            self._extra_free_models = extra_free
        return {"models": models}


def create_app(backend: AlwaysFlowBackend) -> Starlette:
    async def health(_req: Request) -> JSONResponse:
        return JSONResponse({"ok": True, "app": "AlwaysFlow"})

    async def get_state(_req: Request) -> JSONResponse:
        return JSONResponse(backend.state_snapshot())

    async def post_run(req: Request) -> JSONResponse:
        data = await req.json()
        return JSONResponse(backend.start_task(str(data.get("text") or "")))

    async def post_stop(_req: Request) -> JSONResponse:
        backend.stop_task()
        return JSONResponse({"ok": True})

    async def post_pause(_req: Request) -> JSONResponse:
        backend.pause_task()
        return JSONResponse({"ok": True})

    async def post_resume(_req: Request) -> JSONResponse:
        backend.resume_task()
        return JSONResponse({"ok": True})

    async def post_confirm(req: Request) -> JSONResponse:
        data = await req.json()
        backend.answer_confirm(bool(data.get("allow")))
        return JSONResponse({"ok": True})

    async def post_mic_start(_req: Request) -> JSONResponse:
        return JSONResponse(backend.start_mic())

    async def post_mic_stop(_req: Request) -> JSONResponse:
        return JSONResponse(backend.stop_mic())

    async def post_config(req: Request) -> JSONResponse:
        data = await req.json()
        snap = backend.update_config(
            provider=data.get("provider"),
            token_saver=data.get("token_saver"),
            confirmations=data.get("confirmations"),
            auto_free=data.get("auto_free"),
            onboarded=data.get("onboarded"),
        )
        return JSONResponse(snap)

    async def post_key(req: Request) -> JSONResponse:
        data = await req.json()
        return JSONResponse(backend.set_vendor_key(str(data.get("vendor") or ""), str(data.get("key") or "")))

    async def post_quota_refresh(_req: Request) -> JSONResponse:
        backend.refresh_quota_async()
        return JSONResponse({"ok": True})

    async def post_ui_rect(req: Request) -> JSONResponse:
        data = await req.json()
        backend.set_ui_rect(data.get("rect"), hwnd=data.get("hwnd"), pid=data.get("pid"))
        return JSONResponse({"ok": True})

    async def get_dashboard(_req: Request) -> JSONResponse:
        return JSONResponse(backend.dashboard_payload())

    async def get_catalog(_req: Request) -> JSONResponse:
        try:
            return JSONResponse(await backend.live_catalog_payload())
        except Exception as exc:
            return JSONResponse({"models": [], "error": str(exc)}, status_code=502)

    async def ws_endpoint(ws: WebSocket) -> None:
        await ws.accept()
        backend.attach_loop(asyncio.get_running_loop())
        backend._clients.add(ws)
        try:
            await ws.send_text(json.dumps({"type": "state", "state": backend.state_snapshot()}, default=str))
            while True:
                await ws.receive_text()
        except WebSocketDisconnect:
            pass
        finally:
            backend._clients.discard(ws)

    @contextlib.asynccontextmanager
    async def lifespan(_app):
        backend.attach_loop(asyncio.get_running_loop())
        try:
            yield
        finally:
            backend.close()

    app = Starlette(
        routes=[
            Route("/api/health", health, methods=["GET"]),
            Route("/api/state", get_state, methods=["GET"]),
            Route("/api/run", post_run, methods=["POST"]),
            Route("/api/stop", post_stop, methods=["POST"]),
            Route("/api/pause", post_pause, methods=["POST"]),
            Route("/api/resume", post_resume, methods=["POST"]),
            Route("/api/confirm", post_confirm, methods=["POST"]),
            Route("/api/mic/start", post_mic_start, methods=["POST"]),
            Route("/api/mic/stop", post_mic_stop, methods=["POST"]),
            Route("/api/config", post_config, methods=["POST"]),
            Route("/api/key", post_key, methods=["POST"]),
            Route("/api/quota/refresh", post_quota_refresh, methods=["POST"]),
            Route("/api/ui-rect", post_ui_rect, methods=["POST"]),
            Route("/api/dashboard", get_dashboard, methods=["GET"]),
            Route("/api/catalog", get_catalog, methods=["GET"]),
            WebSocketRoute("/ws", ws_endpoint),
        ],
        lifespan=lifespan,
    )
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_methods=["*"],
        allow_headers=["*"],
    )
    return app


def launch_electron_app() -> int:
    root = Path(__file__).resolve().parents[2]
    ui_dir = root / "alwaysflow-ui"
    electron = (
        ui_dir / "node_modules" / "electron" / "dist" / "electron.exe"
        if sys.platform == "win32"
        else ui_dir / "node_modules" / ".bin" / "electron"
    )
    if electron.exists() and (ui_dir / "dist" / "index.html").exists():
        subprocess.Popen([str(electron), str(ui_dir)], cwd=str(ui_dir))
        return 0
    from alwaysflow.win_pill import run_pill

    return run_pill()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="alwaysflow server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8788)
    parser.add_argument("--exclude-pid", type=int, default=None)
    args = parser.parse_args(argv)

    load_user_env_into_process()
    cfg = load_config()
    cfg.runs_dir = _resolve_writable_runs_dir(cfg)
    prefs = load_alwaysflow_prefs()
    if "confirmations" not in cfg.named:
        cfg.confirmations = bool(prefs["confirmations"]) if "confirmations" in prefs else False
    if "provider" not in cfg.named:
        cfg.provider = str(prefs.get("provider") or "openrouter:google/gemini-3-flash-preview")
    token_saver = bool(prefs["token_saver"]) if "token_saver" in prefs else True
    auto_free = bool(prefs.get("auto_free", False))
    onboarded = bool(prefs.get("onboarded", False))

    import uvicorn

    backend = AlwaysFlowBackend(
        cfg,
        token_saver=token_saver,
        auto_free=auto_free,
        onboarded=onboarded,
        exclude_pid=args.exclude_pid,
    )
    app = create_app(backend)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
