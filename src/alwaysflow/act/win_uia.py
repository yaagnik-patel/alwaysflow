"""Windows UI Automation (UIA) element table & element-level execution.

Reads controls from the active non-Pill foreground window into AlwaysFlow's
`ElementTable` format (`#N role "name" @cx,cy`) so any vision model
(Haiku, Sonnet, Gemini, GPT, Ollama) can act using `press #N`,
`type #N "text"`, and `focus #N` instead of guessing raw pixels.

Privacy & Safety:
- Password controls (`UIA_IsPasswordPropertyId`) and anything underneath
  them are emitted with role `"password"` and zero text/value fields.
- Never reads or targets the AlwaysFlow Pill window itself.
"""

from __future__ import annotations

import asyncio
import concurrent.futures
import ctypes
import sys
import threading
import time
import uuid
from ctypes import wintypes
from dataclasses import dataclass
from typing import Any, Callable

from ..commands import Command, ELEMENT_VERBS
from ..elements import ElementStore, ElementTable, MAX_ELEMENTS, parse_table
from ..types import DisplayGeometry, Frame
from .events import OSEvent, plan_events
from .mapping import Mapping

# UIA ControlTypeIds (Windows SDK UIAutomationClient.h)
UIA_BUTTON = 50000
UIA_CHECKBOX = 50002
UIA_COMBOBOX = 50003
UIA_EDIT = 50004
UIA_HYPERLINK = 50005
UIA_IMAGE = 50006
UIA_LISTITEM = 50007
UIA_MENU = 50009
UIA_MENUBAR = 50010
UIA_MENUITEM = 50011
UIA_RADIOBUTTON = 50013
UIA_SLIDER = 50015
UIA_SPINNER = 50016
UIA_TABITEM = 50019
UIA_TEXT = 50020
UIA_TOOLBAR = 50021
UIA_TOOLTIP = 50022
UIA_TREEITEM = 50024
UIA_GROUP = 50026
UIA_DATAITEM = 50029
UIA_DOCUMENT = 50030
UIA_SPLITBUTTON = 50031
UIA_WINDOW = 50032
UIA_PANE = 50033

# UIA PropertyIds
PROP_BOUNDING_RECT = 30001
PROP_PROCESS_ID = 30002
PROP_CONTROL_TYPE = 30003
PROP_NAME = 30005
PROP_HAS_FOCUS = 30008
PROP_IS_ENABLED = 30010
PROP_AUTOMATION_ID = 30011
PROP_CLASS_NAME = 30012
PROP_HELP_TEXT = 30013
PROP_IS_PASSWORD = 30019
PROP_IS_MODAL = 30077
PROP_IS_DIALOG = 30174

ACTIONABLE_UIA_TYPES = {
    UIA_BUTTON,
    UIA_SPLITBUTTON,
    UIA_CHECKBOX,
    UIA_COMBOBOX,
    UIA_EDIT,
    UIA_HYPERLINK,
    UIA_LISTITEM,
    UIA_MENUITEM,
    UIA_RADIOBUTTON,
    UIA_SLIDER,
    UIA_SPINNER,
    UIA_TABITEM,
    UIA_TREEITEM,
    UIA_DATAITEM,
}

# Chromium/Edge outer browser chrome classes that sit above page content.
_CHROME_BAR_CLASSES = (
    "HorizontalTabStripRegionView",
    "TabStrip",
    "TabContainer",
    "BrowserCaptionButtonContainer",
    "CaptionButton",
    "ToolbarView",
    "LocationBarView",
    "InfoBarContainerView",
    "BookmarkBar",
    "BookmarksBar",
    "Omnibox",
    "AppMenuButton",
    "SidePanel",
)
_WINDOW_CHROME_NAMES = {"Minimize", "Maximize", "Restore", "Close", "New Tab", "Tab search"}
_BROWSER_HOST_CLASSES = ("Chrome_WidgetWin_1", "MozillaWindowClass")
_VALUE_ROLES = {"field", "combobox"}
_MAX_SCAN_NODES = 1600
_MAX_VALUE_READS = 40
_MAX_DEPTH = 42


def map_control_type(control_type: int, is_password: bool = False) -> str:
    """Map UIA ControlTypeId to AlwaysFlow canonical element role."""
    if is_password:
        return "password"
    return {
        UIA_BUTTON: "button",
        UIA_SPLITBUTTON: "button",
        UIA_EDIT: "field",
        UIA_DOCUMENT: "document",
        UIA_HYPERLINK: "link",
        UIA_TABITEM: "tab",
        UIA_MENUITEM: "menuitem",
        UIA_DATAITEM: "cell",
        UIA_LISTITEM: "row",
        UIA_TREEITEM: "row",
        UIA_CHECKBOX: "checkbox",
        UIA_RADIOBUTTON: "radio",
        UIA_COMBOBOX: "combobox",
        UIA_SLIDER: "slider",
        UIA_SPINNER: "slider",
        UIA_TEXT: "text",
        UIA_IMAGE: "image",
        UIA_WINDOW: "window",
    }.get(control_type, "group")


def screen_rect_to_frame(
    screen_rect: tuple[float, float, float, float],
    display: DisplayGeometry,
    frame_w: int,
    frame_h: int,
) -> tuple[int, int, int, int]:
    """Convert physical global screen `[left, top, width, height]` into frame pixels."""
    l, t, w, h = screen_rect
    sx = frame_w / max(1.0, float(display.width_pt))
    sy = frame_h / max(1.0, float(display.height_pt))
    fx = round((l - float(display.x)) * sx)
    fy = round((t - float(display.y)) * sy)
    fw = max(1, round(w * sx))
    fh = max(1, round(h * sy))
    return fx, fy, fw, fh


def frame_rect_to_global_center(
    el: dict[str, Any],
    frame: Frame,
) -> tuple[float, float, tuple[float, float, float, float]]:
    """Map an element dict's frame rect into global `(cx, cy, (gl, gt, gr, gb))`."""
    mapping = Mapping.for_frame(frame)
    x = float(el["x"])
    y = float(el["y"])
    w = max(1.0, float(el["w"]))
    h = max(1.0, float(el["h"]))
    gl, gt = mapping.to_global(x, y)
    gr, gb = mapping.to_global(x + w, y + h)
    return (gl + gr) / 2.0, (gt + gb) / 2.0, (gl, gt, gr, gb)


def safe_click_point(
    global_box: tuple[float, float, float, float],
    pill_rect: tuple[int, int, int, int] | None,
) -> tuple[float, float] | None:
    """Pick a click point inside `global_box` avoiding `pill_rect`.

    Returns `None` if the element is completely covered by the Pill.
    """
    gl, gt, gr, gb = global_box
    cx, cy = (gl + gr) / 2.0, (gt + gb) / 2.0
    if pill_rect is None:
        return cx, cy
    pl, pt, pr, pb = pill_rect
    pad = 8.0

    def in_pill(px: float, py: float) -> bool:
        return (pl - pad) <= px <= (pr + pad) and (pt - pad) <= py <= (pb + pad)

    if not in_pill(cx, cy):
        return cx, cy

    mx = min(8.0, max(2.0, (gr - gl) * 0.15))
    my = min(8.0, max(2.0, (gb - gt) * 0.15))
    candidates = [
        (gl + mx, cy),
        (gr - mx, cy),
        (cx, gt + my),
        (cx, gb - my),
        (gl + mx, gt + my),
        (gr - mx, gb - my),
    ]
    for px, py in candidates:
        if gl <= px <= gr and gt <= py <= gb and not in_pill(px, py):
            return px, py
    return None


@dataclass
class UIACandidate:
    role: str
    title: str
    label: str
    value: str
    auto_id: str
    x: int
    y: int
    w: int
    h: int
    enabled: bool
    is_password: bool
    layer: str | None
    dialog_text: str | None
    tier: int  # 0 = modal/menu/popover, 1 = app/web content, 2 = browser/window chrome
    order: int


_ROLE_PRIORITY = {
    "password": 0,
    "field": 1,
    "combobox": 2,
    "button": 3,
    "link": 4,
    "checkbox": 5,
    "radio": 6,
    "menuitem": 7,
    "tab": 8,
    "slider": 9,
    "cell": 10,
    "row": 11,
}


def rank_and_dedupe_candidates(candidates: list[UIACandidate], limit: int = MAX_ELEMENTS) -> list[dict[str, Any]]:
    """Deduplicate overlapping wrapper controls (e.g. ListItem + Button) and rank cleanly.

    Top-layer controls (dialogs, menus, popovers) come first, then main viewport/app
    controls, then window/browser chrome so tabs never crowd out page controls.
    """
    best_by_rect_name: dict[tuple[str, int, int, int, int], UIACandidate] = {}
    ordered: list[UIACandidate] = []

    for c in candidates:
        if c.w <= 1 or c.h <= 1:
            continue
        key_name = "" if c.is_password else c.title.lower()[:40]
        # Bucket rect slightly so nested ListItem/Button wrappers collapse to the tighter role
        bucket = (key_name, round(c.x / 6), round(c.y / 6), round(c.w / 10), round(c.h / 10))
        prev = best_by_rect_name.get(bucket)
        if prev is not None and not c.is_password and not prev.is_password:
            prev_rank = _ROLE_PRIORITY.get(prev.role, 50)
            cur_rank = _ROLE_PRIORITY.get(c.role, 50)
            if cur_rank < prev_rank:
                best_by_rect_name[bucket] = c
                idx = ordered.index(prev)
                ordered[idx] = c
            continue
        best_by_rect_name[bucket] = c
        ordered.append(c)

    ordered.sort(key=lambda c: (c.tier, c.order))
    out: list[dict[str, Any]] = []
    for n, c in enumerate(ordered[:limit], start=1):
        row: dict[str, Any] = {
            "n": n,
            "role": "password" if c.is_password else c.role,
            "x": c.x,
            "y": c.y,
            "w": c.w,
            "h": c.h,
        }
        if not c.enabled:
            row["enabled"] = False
        if c.layer:
            row["layer"] = c.layer
        if not c.is_password:
            if c.title:
                row["title"] = c.title
            if c.label and c.label != c.title:
                row["label"] = c.label
            if c.auto_id:
                row["id"] = c.auto_id
            if c.value:
                row["value"] = c.value
            if c.dialog_text:
                row["dialog"] = c.dialog_text
        out.append(row)
    return out


class _COMWorker:
    """Runs all COM / UIA calls on one dedicated COM thread."""

    def __init__(self) -> None:
        self._executor = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="alwaysflow-uia")

    def submit(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> concurrent.futures.Future:
        return self._executor.submit(fn, *args, **kwargs)

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False)


class WinUIAService:
    """Thread-safe Windows UI Automation scanner + Chromium accessibility waker."""

    def __init__(
        self,
        own_hwnd_getter: Callable[[], int | None],
        pill_rect_getter: Callable[[], tuple[int, int, int, int] | None] | None = None,
        element_limit: int = MAX_ELEMENTS,
    ) -> None:
        self._own_hwnd_getter = own_hwnd_getter
        self._pill_rect_getter = pill_rect_getter
        self._element_limit = max(10, min(MAX_ELEMENTS, int(element_limit)))
        self._worker = _COMWorker()
        self._uia = None
        self._uia_mod = None
        self._cache = None
        self._acc_mod = None
        self._woken_hwnds: dict[int, float] = {}
        self._live_map: dict[tuple[str, int], dict[str, Any]] = {}
        self._last_table_id: str | None = None

    def close(self) -> None:
        self._worker.shutdown()

    def _ensure_uia_on_worker(self) -> None:
        if self._uia is not None:
            return
        import comtypes
        import comtypes.client

        try:
            comtypes.CoInitializeEx(0)
        except OSError:
            pass
        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as uia_mod

        self._uia_mod = uia_mod
        self._uia = comtypes.client.CreateObject(
            "{FF48DBA4-60EF-4201-AA87-54103EEF594E}",
            interface=uia_mod.IUIAutomation,
        )
        cache = self._uia.CreateCacheRequest()
        for pid in (
            PROP_BOUNDING_RECT,
            PROP_PROCESS_ID,
            PROP_CONTROL_TYPE,
            PROP_NAME,
            PROP_HAS_FOCUS,
            PROP_IS_ENABLED,
            PROP_AUTOMATION_ID,
            PROP_CLASS_NAME,
            PROP_HELP_TEXT,
            PROP_IS_PASSWORD,
        ):
            cache.AddProperty(pid)
        for pid in (PROP_IS_MODAL, PROP_IS_DIALOG):
            try:
                cache.AddProperty(pid)
            except Exception:
                pass
        cache.TreeScope = uia_mod.TreeScope_Subtree
        cache.TreeFilter = self._uia.ControlViewCondition
        self._cache = cache

    def _pick_target_hwnd(self, preferred_hwnd: int | None) -> int | None:
        if sys.platform != "win32":
            return None
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        own = self._own_hwnd_getter() or 0

        def _valid(h: int | None) -> bool:
            if not h or int(h) == int(own):
                return False
            if not user32.IsWindow(h) or not user32.IsWindowVisible(h) or user32.IsIconic(h):
                return False
            buf = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(h, buf, 128)
            if buf.value in {"Shell_TrayWnd", "Progman", "WorkerW", "Windows.UI.Core.CoreWindow"}:
                return False
            return True

        fg = user32.GetForegroundWindow()
        if _valid(fg):
            return int(fg)
        if _valid(preferred_hwnd):
            return int(preferred_hwnd)

        found: list[int] = []

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _cb(h, _lp):
            if _valid(h):
                t = ctypes.create_unicode_buffer(256)
                user32.GetWindowTextW(h, t, 256)
                if t.value.strip():
                    found.append(int(h))
                    return False
            return True

        user32.EnumWindows(_cb, 0)
        return found[0] if found else None

    def _wake_browser_dom_on_worker(self, hwnd: int) -> bool:
        """Chromium/Edge enables web accessibility lazily until queried via MSAA accHitTest."""
        now = time.monotonic()
        if now - self._woken_hwnds.get(hwnd, 0.0) < 4.0:
            return False
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        buf = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(hwnd, buf, 128)
        if buf.value not in _BROWSER_HOST_CLASSES:
            return False

        import comtypes
        import comtypes.client

        if self._acc_mod is None:
            comtypes.client.GetModule("oleacc.dll")
            from comtypes.gen import Accessibility as acc_mod

            self._acc_mod = acc_mod
        acc_mod = self._acc_mod
        oleacc = ctypes.oledll.oleacc
        ptr = ctypes.POINTER(acc_mod.IAccessible)()
        hr = oleacc.AccessibleObjectFromWindow(hwnd, -4, ctypes.byref(acc_mod.IAccessible._iid_), ctypes.byref(ptr))
        if hr == 0 and ptr:
            rc = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rc))
            cx = (rc.left + rc.right) // 2
            cy = (rc.top + rc.bottom) // 2
            try:
                ptr.accHitTest(cx, cy)
            except Exception:
                pass
            try:
                self._uia.ElementFromPoint(wintypes.POINT(cx, cy))
            except Exception:
                pass
            self._woken_hwnds[hwnd] = now
            return True
        return False

    def _is_browser_hwnd(self, hwnd: int) -> bool:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        buf = ctypes.create_unicode_buffer(128)
        user32.GetClassNameW(hwnd, buf, 128)
        return buf.value in _BROWSER_HOST_CLASSES

    def _find_browser_doc(self, hwnd: int) -> Any | None:
        try:
            doc_cond = self._uia.CreatePropertyCondition(PROP_CONTROL_TYPE, UIA_DOCUMENT)
            raw_root = self._uia.ElementFromHandle(hwnd)
            return raw_root.FindFirst(self._uia_mod.TreeScope_Subtree, doc_cond)
        except Exception:
            return None

    def _read_tree_on_worker(
        self,
        seq: int,
        width: int,
        height: int,
        display: DisplayGeometry,
        preferred_hwnd: int | None,
    ) -> ElementTable | None:
        self._ensure_uia_on_worker()
        hwnd = self._pick_target_hwnd(preferred_hwnd)
        if not hwnd:
            return None

        candidates: list[UIACandidate] = []
        is_browser = self._is_browser_hwnd(hwnd)
        doc_el = self._find_browser_doc(hwnd) if is_browser else None
        if is_browser and doc_el is None and self._wake_browser_dom_on_worker(hwnd):
            time.sleep(0.14)
            doc_el = self._find_browser_doc(hwnd)

        if doc_el is not None:
            try:
                doc_cached = doc_el.BuildUpdatedCache(self._cache)
                doc_cands, _ = self._walk_cached_tree(doc_cached, display, width, height)
                candidates.extend(doc_cands)
            except Exception:
                pass

        root = self._uia.ElementFromHandleBuildCache(hwnd, self._cache)
        root_cands, has_web_content = self._walk_cached_tree(root, display, width, height)
        if not is_browser and not has_web_content and self._wake_browser_dom_on_worker(hwnd):
            time.sleep(0.12)
            root = self._uia.ElementFromHandleBuildCache(hwnd, self._cache)
            root_cands, _ = self._walk_cached_tree(root, display, width, height)

        if doc_el is not None:
            # Keep dialogs/menus/popovers + address bar/chrome from root while preferring real web DOM from doc_cached.
            for c in root_cands:
                if c.tier != 1:
                    c.order += 10000
                    candidates.append(c)
        else:
            candidates.extend(root_cands)

        pill_rect = self._pill_rect_getter() if self._pill_rect_getter else None
        filtered_candidates: list[UIACandidate] = []
        mapping_probe = Frame(
            seq=seq,
            t=time.monotonic(),
            display=display,
            width=width,
            height=height,
            jpeg=b"",
        )
        for c in candidates:
            if pill_rect is not None:
                _, _, gbox = frame_rect_to_global_center(
                    {"x": c.x, "y": c.y, "w": c.w, "h": c.h},
                    mapping_probe,
                )
                if safe_click_point(gbox, pill_rect) is None:
                    continue
            filtered_candidates.append(c)

        els = rank_and_dedupe_candidates(filtered_candidates, limit=self._element_limit)
        if not els:
            return None

        table_id = f"win_{uuid.uuid4().hex[:10]}"
        payload = {
            "table": table_id,
            "frame_seq": seq,
            "frame": [width, height],
            "elements": els,
        }
        table = parse_table(payload)
        self._last_table_id = table.table
        return table

    def _walk_cached_tree(
        self,
        root: Any,
        display: DisplayGeometry,
        frame_w: int,
        frame_h: int,
    ) -> tuple[list[UIACandidate], bool]:
        candidates: list[UIACandidate] = []
        visited = 0
        value_reads = 0
        in_page_count = 0
        value_pat_id = getattr(self._uia_mod, "UIA_ValuePatternId", 10002)
        value_iface = getattr(self._uia_mod, "IUIAutomationValuePattern", None)

        def cached_bool_prop(el: Any, pid: int) -> bool:
            try:
                v = el.GetCachedPropertyValue(pid)
                return bool(v)
            except Exception:
                return False

        def walk(
            el: Any,
            depth: int,
            under_password: bool,
            layer: str | None,
            dialog_text: str | None,
            in_browser_chrome: bool,
        ) -> None:
            nonlocal visited, value_reads, in_page_count
            if visited >= _MAX_SCAN_NODES or depth > _MAX_DEPTH:
                return
            visited += 1
            try:
                ct = int(el.CachedControlType)
            except Exception:
                return
            try:
                cls = (el.CachedClassName or "")
            except Exception:
                cls = ""
            try:
                name = (el.CachedName or "").strip()
            except Exception:
                name = ""
            try:
                is_password = bool(el.CachedIsPassword)
            except Exception:
                is_password = False

            if ct == UIA_DOCUMENT:
                in_page_count += 1

            cur_in_chrome = in_browser_chrome or any(k in cls for k in _CHROME_BAR_CLASSES)
            if ct == UIA_WINDOW and depth > 0:
                is_dlg = cached_bool_prop(el, PROP_IS_DIALOG) or cached_bool_prop(el, PROP_IS_MODAL) or cls == "#32770"
            else:
                is_dlg = cached_bool_prop(el, PROP_IS_DIALOG) or cached_bool_prop(el, PROP_IS_MODAL)

            cur_layer = layer
            cur_dialog = dialog_text
            if is_dlg and not cur_in_chrome:
                cur_layer = "dialog"
                if name and not is_password:
                    cur_dialog = name[:100]
            elif ct == UIA_MENU:
                cur_layer = "menu"
            elif (ct == UIA_TOOLTIP or (ct == UIA_PANE and cached_bool_prop(el, PROP_IS_MODAL))) and not cur_in_chrome:
                cur_layer = "popover"

            if ct in ACTIONABLE_UIA_TYPES:
                try:
                    rc = el.CachedBoundingRectangle
                    sw = float(rc.right - rc.left)
                    sh = float(rc.bottom - rc.top)
                    if sw > 1 and sh > 1:
                        fx, fy, fw, fh = screen_rect_to_frame(
                            (float(rc.left), float(rc.top), sw, sh),
                            display,
                            frame_w,
                            frame_h,
                        )
                        cx, cy = fx + fw // 2, fy + fh // 2
                        if 0 <= cx < frame_w and 0 <= cy < frame_h:
                            pw = under_password or is_password
                            role = map_control_type(ct, is_password=pw)
                            try:
                                enabled = bool(el.CachedIsEnabled)
                            except Exception:
                                enabled = True
                            auto_id = ""
                            help_text = ""
                            val_text = ""
                            if not pw:
                                try:
                                    auto_id = (el.CachedAutomationId or "").strip()[:80]
                                except Exception:
                                    pass
                                try:
                                    help_text = (el.CachedHelpText or "").strip()[:120]
                                except Exception:
                                    pass
                                if role in _VALUE_ROLES and value_iface is not None and value_reads < _MAX_VALUE_READS:
                                    value_reads += 1
                                    try:
                                        pat = el.GetCurrentPatternAs(value_pat_id, value_iface._iid_)
                                        if pat:
                                            v = pat.CurrentValue
                                            if isinstance(v, str) and v.strip():
                                                val_text = v.strip()[:120]
                                    except Exception:
                                        pass
                            is_win_chrome = cur_in_chrome or (ct == UIA_BUTTON and name in _WINDOW_CHROME_NAMES)
                            tier = 0 if cur_layer else (2 if is_win_chrome else 1)
                            if tier == 1:
                                in_page_count += 1
                            # Keep meaningful actionable controls (skip empty unnamed rows/panes and duplicate tab-close icons)
                            if is_win_chrome and name == "Close":
                                pass
                            elif pw or name or auto_id or role in {"field", "combobox", "checkbox", "radio"}:
                                candidates.append(
                                    UIACandidate(
                                        role=role,
                                        title="" if pw else name[:160],
                                        label="" if pw else help_text,
                                        value="" if pw else val_text,
                                        auto_id="" if pw else auto_id,
                                        x=fx,
                                        y=fy,
                                        w=fw,
                                        h=fh,
                                        enabled=enabled,
                                        is_password=pw,
                                        layer=cur_layer,
                                        dialog_text=None if pw else cur_dialog,
                                        tier=tier,
                                        order=len(candidates),
                                    )
                                )
                except Exception:
                    pass

            try:
                children = el.GetCachedChildren()
            except Exception:
                return
            if not children:
                return
            n_ch = children.Length
            for i in range(n_ch):
                if visited >= _MAX_SCAN_NODES:
                    break
                try:
                    ch = children.GetElement(i)
                except Exception:
                    continue
                walk(ch, depth + 1, under_password or is_password, cur_layer, cur_dialog, cur_in_chrome)

        walk(root, 0, False, None, None, False)
        return candidates, in_page_count > 0

    async def capture_table(
        self,
        seq: int,
        width: int,
        height: int,
        display: DisplayGeometry,
        preferred_hwnd: int | None = None,
    ) -> ElementTable | None:
        loop = asyncio.get_running_loop()
        fut = self._worker.submit(self._read_tree_on_worker, seq, width, height, display, preferred_hwnd)
        return await asyncio.wrap_future(fut, loop=loop)


class LiveWinElementStore(ElementStore):
    """On-demand Windows UIA `ElementStore` backing `Brain.elements`."""

    def __init__(
        self,
        service: WinUIAService,
        display_getter: Callable[[], DisplayGeometry],
        preferred_hwnd_getter: Callable[[], int | None],
        *,
        min_refresh_s: float = 0.14,
    ) -> None:
        super().__init__()
        self._service = service
        self._display_getter = display_getter
        self._preferred_hwnd_getter = preferred_hwnd_getter
        self._min_refresh_s = min_refresh_s
        self._last_scan_t = 0.0
        self._dirty = True
        self._scan_lock: asyncio.Lock | None = None

    def mark_dirty(self) -> None:
        self._dirty = True

    async def wait_for(self, seq: int, width: int, height: int, timeout: float = 0.3) -> ElementTable | None:
        if self._scan_lock is None:
            self._scan_lock = asyncio.Lock()
        async with self._scan_lock:
            now = time.monotonic()
            t = self.latest
            fresh = (
                t is not None
                and not self._dirty
                and t.fits(width, height)
                and (t.frame_seq >= seq or (now - self._last_scan_t) < self._min_refresh_s)
            )
            if fresh and t is not None:
                t.frame_seq = max(t.frame_seq, seq)
                return t
            try:
                async with asyncio.timeout(max(0.8, timeout + 0.6)):
                    table = await self._service.capture_table(
                        seq,
                        width,
                        height,
                        self._display_getter(),
                        self._preferred_hwnd_getter(),
                    )
            except Exception:
                table = None
            self._last_scan_t = time.monotonic()
            if table is not None:
                self._dirty = False
                self.put(table)
                return table
            self._dirty = False
            return self.for_frame(width, height)


async def execute_win_element_command(
    executor,
    cmd: Command,
    frame: Frame | None,
    res,
    *,
    pill_rect_getter: Callable[[], tuple[int, int, int, int] | None] | None = None,
    element_store: LiveWinElementStore | None = None,
) -> None:
    """Execute `el_press`, `el_focus`, or `el_type` via verified element coordinates."""
    if cmd.verb not in ELEMENT_VERBS:
        res.error = f"unsupported element verb: {cmd.verb}"
        return
    if frame is None:
        res.error = "stale_target"
        return
    el = cmd.args.get("element")
    if not isinstance(el, dict) or not all(k in el for k in ("x", "y", "w", "h")):
        res.error = "stale_target"
        return

    _, _, gbox = frame_rect_to_global_center(el, frame)
    pill_rect = pill_rect_getter() if pill_rect_getter else None
    pt = safe_click_point(gbox, pill_rect)
    if pt is None:
        res.error = "cannot act on element covered by the AlwaysFlow Pill window"
        return
    gx, gy = round(pt[0]), round(pt[1])

    from copy import deepcopy

    if cmd.verb == "el_type":
        text = cmd.args.get("text", "")
        limit = getattr(executor.backend, "max_type_chars", None)
        if limit is not None and len(text) > limit:
            from .executor import type_refusal

            res.error = type_refusal(len(text), limit)
            return

    # Map global point back to frame coordinates so Executor._post_events & Mapping apply uniformly.
    mapping = Mapping.for_frame(frame)
    sx, sy = mapping.to_shot(float(gx), float(gy))
    fx, fy = round(sx), round(sy)

    if cmd.verb in {"el_press", "el_focus"}:
        click_cmd = Command("click", {"x": fx, "y": fy, "button": "left", "count": 1}, f"click {fx} {fy} left", cmd.index)
        res.events = plan_events(click_cmd, mapping, deepcopy(executor.held))
        try:
            await executor._post_events(res)
        except BaseException:
            executor.release_all()
            raise
        if res.error:
            executor.release_all()
        res.posted_t = executor.clock.now()
        res.injected = bool(executor.live and res.error is None)
        if res.injected and element_store is not None:
            element_store.mark_dirty()
        return

    # el_type: click to focus the element, settle briefly, then type text
    click_cmd = Command("click", {"x": fx, "y": fy, "button": "left", "count": 1}, f"click {fx} {fy} left", cmd.index)
    click_res_events = plan_events(click_cmd, mapping, deepcopy(executor.held))
    type_cmd = Command("type", {"text": cmd.args["text"]}, f'type "{cmd.args["text"]}"', cmd.index)
    type_events = plan_events(type_cmd, mapping, deepcopy(executor.held))
    res.events = click_res_events + [OSEvent("sleep", ms=45)] + type_events
    try:
        await executor._post_events(res)
    except BaseException:
        executor.release_all()
        raise
    if res.error:
        executor.release_all()
    res.posted_t = executor.clock.now()
    res.injected = bool(executor.live and res.error is None)
    if res.injected and element_store is not None:
        element_store.mark_dirty()
