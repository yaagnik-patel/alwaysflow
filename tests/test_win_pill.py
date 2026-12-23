"""Offline unit tests for Windows Pill, arrow overlay, and open handler."""

from __future__ import annotations

import asyncio
import sys
from unittest.mock import patch

import pytest

from alwaysflow.act.executor import Executor
from alwaysflow.act.open_win import open_target_windows
from alwaysflow.clock import SessionClock
from alwaysflow.commands import parse_line
from alwaysflow.win_overlay import WIN_H, WIN_W, WindowsArrowOverlay, _premultiplied_bgra, render_arrow_frame


def test_render_arrow_frame_dimensions_and_premultiplied():
    img = render_arrow_frame(label="Click", ripple_progress=0.35, pressed=True, opacity=0.9)
    assert img.size == (WIN_W, WIN_H)
    assert img.mode == "RGBA"
    bgra = _premultiplied_bgra(img)
    assert len(bgra) == WIN_W * WIN_H * 4
    # At hotspot (36, 36) the arrow tip is drawn, so alpha must be non-zero
    idx = (36 * WIN_W + 36) * 4
    assert bgra[idx + 3] > 0


@pytest.mark.skipif(sys.platform != "win32", reason="Windows-only layered overlay test")
def test_arrow_overlay_lifecycle():
    overlay = WindowsArrowOverlay().start()
    try:
        assert overlay._error is None
        overlay.move_to(120, 120, "Move")
        overlay.touch_at(140, 140, "Click", pressed=True)
        overlay.release_at(140, 140)
        overlay.hide()
    finally:
        overlay.stop()


def test_open_target_windows_rejects_control_chars_and_empty():
    with pytest.raises(ValueError):
        open_target_windows("")
    with pytest.raises(ValueError):
        open_target_windows("notepad\nrm -rf")


def test_open_target_windows_url_and_executor():
    opened = []
    with patch("alwaysflow.act.open_win.os.startfile", side_effect=lambda t: opened.append(t), create=True):
        kind, name = open_target_windows("https://github.com")
    assert kind == "url"
    assert name == "https://github.com"
    assert opened == ["https://github.com"]

    cmd = parse_line('open "https://example.com"')
    assert cmd is not None
    ex = Executor(None, SessionClock(), live=True, open_handler=lambda t: ("url", t))
    res = asyncio.run(ex.execute(cmd, None))
    assert res.error is None
    assert res.opened_kind == "url"
    assert res.opened_app == "https://example.com"
    assert res.injected is True


def test_cli_pill_help():
    from alwaysflow.cli import build_parser
    import alwaysflow.win_pill  # noqa: F401 - ensure all imports resolve cleanly

    parser = build_parser()
    args = parser.parse_args(["pill", "--no-confirm", "--foreground"])
    assert args.cmd == "pill"
    assert args.no_confirm is True
    assert args.foreground is True


def test_pill_session_runner_instant_command_end_to_end(tmp_path):
    import queue
    from PIL import Image
    from alwaysflow.config import Config
    from alwaysflow.types import DisplayGeometry
    from alwaysflow.win_pill import PillSessionRunner

    class FakeBackend:
        name = "fake_cap"

        def grab(self, display, max_edge):
            return Image.new("RGB", (640, 480), (20, 30, 40))

    class FakeInput:
        name = "fake_input"
        max_type_chars = 1000

        def __init__(self):
            self.events = []

        def post(self, ev):
            self.events.append(ev)

    class FakeMonitor:
        error = None

        def __init__(self, ks, on_user_input=None, on_kill=None):
            self.on_user_input = on_user_input

        def start(self):
            return self

        def stop(self):
            pass

        def idle_for(self):
            return 10.0

    class DummyOverlay:
        def move_to(self, *a, **kw):
            pass

        def touch_at(self, *a, **kw):
            pass

        def release_at(self, *a, **kw):
            pass

    cfg = Config(
        provider="fake:demo",
        decider="local",
        data_dir=str(tmp_path / "data"),
        runs_dir=str(tmp_path / "runs"),
    )
    q = queue.Queue()

    async def confirm_no(c, v):
        return True

    runner = PillSessionRunner(cfg, DummyOverlay(), q, lambda: 0, confirm_no)
    fake_input = FakeInput()

    with (
        patch("alwaysflow.win_pill.pick_display", return_value=DisplayGeometry(1, 0, 0, 640, 480, 1.0)),
        patch("alwaysflow.win_pill.cursor_position", return_value=(320, 240)),
        patch("alwaysflow.win_pill.make_backend", return_value=FakeBackend()),
        patch("alwaysflow.win_pill._TrackedWindowsBackend", return_value=fake_input),
        patch("alwaysflow.win_pill.UserInputMonitor", FakeMonitor),
    ):
        asyncio.run(runner._run_async("scroll down", None))

    events = []
    while not q.empty():
        events.append(q.get_nowait())
    assert any(k == "done" and p.get("status") == "done" for k, p in events), events
    assert len(fake_input.events) > 0


def test_tracked_backend_blocks_self_clicks_and_pause_resume():
    import queue
    from alwaysflow.act.events import OSEvent
    from alwaysflow.config import Config
    from alwaysflow.win_pill import PillSessionRunner, _TrackedWindowsBackend

    class DummyOverlay:
        def move_to(self, *a, **kw):
            pass

        def touch_at(self, *a, **kw):
            pass

        def release_at(self, *a, **kw):
            pass

    b = _TrackedWindowsBackend(DummyOverlay(), pill_rect_getter=lambda: (500, 900, 1160, 960))
    with pytest.raises(ValueError, match="AlwaysFlow"):
        b.post(OSEvent("mouse_down", x=800.0, y=930.0, button="left"))
    with pytest.raises(ValueError, match="AlwaysFlow"):
        b.post(OSEvent("mouse_drag", x=500.0, y=900.0))
    with patch.object(b, "_dispatch") as mock_dispatch:
        b.post(OSEvent("scroll", x=800.0, y=930.0, dy=-3))
        assert mock_dispatch.called

    runner = PillSessionRunner(Config(), DummyOverlay(), queue.Queue(), lambda: 0, lambda c, v: None)
    runner._is_running = True
    runner.pause()
    assert runner.is_paused is True
    runner.resume()
    assert runner.is_paused is False
    asyncio.run(runner._wait_if_paused())


def test_alwaysflow_orb_renderer_and_lifecycle():
    from alwaysflow.win_orb import ORB_SIZE, OrbRenderer, WindowsWorkingOrb, alwaysflow_asset

    assert alwaysflow_asset("alwaysflow_logo.png") is not None
    assert alwaysflow_asset("alwaysflow.ico") is not None

    frame = OrbRenderer().render(angle_deg=90.0, breath=0.75, paused=False)
    assert frame.size == (ORB_SIZE, ORB_SIZE)
    assert frame.mode == "RGBA"

    if sys.platform == "win32":
        clicked = []
        orb = WindowsWorkingOrb(on_click=lambda: clicked.append(True)).start()
        try:
            assert orb._error is None
            orb.show_at(200, 200)
            orb.set_paused(True)
            assert orb.rect() == (200, 200, 200 + ORB_SIZE, 200 + ORB_SIZE)
            orb.hide()
            assert orb.rect() is None
        finally:
            orb.stop()


def test_resolve_writable_runs_dir_handles_readonly_cwd(tmp_path, monkeypatch):
    from alwaysflow.config import Config
    from alwaysflow.win_pill import _resolve_writable_runs_dir

    monkeypatch.chdir("C:\\Windows\\System32")
    cfg = Config(runs_dir="runs", data_dir=str(tmp_path / "data"))
    resolved = _resolve_writable_runs_dir(cfg)
    assert resolved != "runs"
    assert "System32" not in resolved
