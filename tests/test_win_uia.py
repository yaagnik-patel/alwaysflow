"""Tests for Windows UI Automation element tables and element execution."""

from __future__ import annotations

import asyncio
import sys
import time
from types import SimpleNamespace

import pytest

from alwaysflow.act.executor import Executor
from alwaysflow.act.win_uia import (
    UIACandidate,
    WinUIAService,
    execute_win_element_command,
    frame_rect_to_global_center,
    map_control_type,
    rank_and_dedupe_candidates,
    safe_click_point,
    screen_rect_to_frame,
)
from alwaysflow.clock import SessionClock
from alwaysflow.commands import parse_line
from alwaysflow.elements import ElementTable, parse_table
from alwaysflow.types import DisplayGeometry, Frame


def test_map_control_type_and_password_privacy():
    assert map_control_type(50000) == "button"
    assert map_control_type(50004) == "field"
    assert map_control_type(50004, is_password=True) == "password"
    assert map_control_type(50005) == "link"
    assert map_control_type(50019) == "tab"


def test_screen_rect_to_frame_and_back():
    disp = DisplayGeometry(1, 0, 0, 1920, 1080, 1.0)
    fx, fy, fw, fh = screen_rect_to_frame((960.0, 540.0, 192.0, 54.0), disp, 1280, 720)
    assert (fx, fy, fw, fh) == (640, 360, 128, 36)

    frame = Frame(seq=1, t=0.0, display=disp, width=1280, height=720, jpeg=b"")
    cx, cy, gbox = frame_rect_to_global_center({"x": fx, "y": fy, "w": fw, "h": fh}, frame)
    assert abs(cx - 1056.0) < 2.0
    assert abs(cy - 567.0) < 2.0
    assert gbox[2] > gbox[0] and gbox[3] > gbox[1]


def test_safe_click_point_avoids_pill_rect():
    pill = (400, 20, 1100, 100)
    # Completely inside Pill -> None
    assert safe_click_point((500, 30, 600, 70), pill) is None
    # Partially overlapping -> shifts to visible edge inside box
    pt = safe_click_point((350, 30, 600, 70), pill)
    assert pt is not None
    assert 350 <= pt[0] < 392


def test_rank_and_dedupe_prioritizes_dialogs_and_page_over_chrome_and_hides_password_text():
    cands = [
        UIACandidate("tab", "Tab 1", "", "", "", 10, 5, 100, 30, True, False, None, None, tier=2, order=0),
        UIACandidate("row", "Site operations", "", "", "", 40, 200, 160, 32, True, False, None, None, tier=1, order=1),
        UIACandidate("button", "Site operations", "", "", "", 40, 200, 160, 32, True, False, None, None, tier=1, order=2),
        UIACandidate("field", "PasswordSecretName", "pw", "hunter2", "pw1", 100, 300, 200, 30, True, True, None, None, tier=1, order=3),
        UIACandidate("button", "Confirm", "", "", "", 300, 400, 90, 30, True, False, "dialog", "Delete?", tier=0, order=4),
    ]
    ranked = rank_and_dedupe_candidates(cands, limit=20)
    # Dialog Confirm comes first (tier=0)
    assert ranked[0]["title"] == "Confirm"
    assert ranked[0]["layer"] == "dialog"
    # Nested row+button "Site operations" deduplicated to higher-priority button
    titles = [r.get("title") for r in ranked]
    assert titles.count("Site operations") == 1
    assert any(r["role"] == "button" and r.get("title") == "Site operations" for r in ranked)
    # Password stripped of title/label/value/id
    pw_rows = [r for r in ranked if r["role"] == "password"]
    assert len(pw_rows) == 1
    assert "title" not in pw_rows[0]
    assert "value" not in pw_rows[0]
    assert "PasswordSecretName" not in str(ranked)
    assert "hunter2" not in str(ranked)
    # Chrome tab placed last (tier=2)
    assert ranked[-1]["role"] == "tab"


def test_element_commands_execute_through_executor():
    class FakeBackend:
        max_type_chars = 1000

        def __init__(self):
            self.events = []

        def post(self, ev):
            self.events.append(ev)

    disp = DisplayGeometry(1, 0, 0, 1280, 720, 1.0)
    frame = Frame(seq=2, t=time.monotonic(), display=disp, width=1280, height=720, jpeg=b"")
    table = parse_table(
        {
            "table": "t1",
            "frame_seq": 2,
            "frame": [1280, 720],
            "elements": [
                {"n": 1, "role": "button", "title": "Save", "x": 100, "y": 200, "w": 80, "h": 32},
                {"n": 2, "role": "field", "title": "Search", "x": 300, "y": 150, "w": 200, "h": 32},
            ],
        }
    )

    backend = FakeBackend()

    async def el_handler(ex, cmd, fr, res):
        await execute_win_element_command(ex, cmd, fr, res)

    ex = Executor(backend, SessionClock(), live=True, element_handler=el_handler)

    press_cmd = parse_line("press #1", width=1280, height=720, elements=table)
    assert press_cmd is not None and press_cmd.verb == "el_press"
    r1 = asyncio.run(ex.execute(press_cmd, frame))
    assert r1.error is None and r1.injected is True
    assert any(ev.kind == "mouse_down" and abs(ev.x - 140) <= 2 and abs(ev.y - 216) <= 2 for ev in backend.events)

    backend.events.clear()
    type_cmd = parse_line('type #2 "hello"', width=1280, height=720, elements=table)
    assert type_cmd is not None and type_cmd.verb == "el_type"
    r2 = asyncio.run(ex.execute(type_cmd, frame))
    assert r2.error is None and r2.injected is True
    assert any(ev.kind == "mouse_down" and abs(ev.x - 400) <= 2 for ev in backend.events)
    assert any(ev.kind == "unicode" and ev.text == "hello" for ev in backend.events)


@pytest.mark.skipif(sys.platform != "win32", reason="Windows UIA integration check")
def test_win_uia_service_reads_active_window():
    svc = WinUIAService(own_hwnd_getter=lambda: None)
    try:
        disp = DisplayGeometry(1, 0, 0, 1920, 1080, 1.0)
        table = asyncio.run(svc.capture_table(1, 1280, 720, disp))
        assert table is None or isinstance(table, ElementTable)
    finally:
        svc.close()
