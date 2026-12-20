"""File panel subset from gemini-task-bridge (MIT).
Copyright (c) 2026 xsj0413abc-ui. See vendor/LICENSE and NOTICE.md.
"""
from __future__ import annotations

import contextlib
import ctypes
from pathlib import Path
import re
import time
from typing import Any, Callable, Iterable, Iterator

FILE_ITEM_TITLES = ("文件", "Files", "File", "Upload files")
ATTACH_DESCS = ("附加", "Attach", "Add files and tools")
DOWNLOADS_LABELS = ("下载", "Downloads")
SIDEBAR_DESCS = ("边栏", "Sidebar")
OPEN_TITLES = ("打开", "Open")
ATTACHMENT_PREVIEW_DESCS = ("Preview attachment", "预览附件")
class _CGPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class _MultiSelectRefused(Exception):
    pass


def _cf_array(cf: Any, items: list[int]) -> int:
    """CFArray of AX elements (caller releases)."""
    cf.CFArrayCreate.restype = ctypes.c_void_p
    cf.CFArrayCreate.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p), ctypes.c_long, ctypes.c_void_p]
    callbacks = ctypes.addressof(ctypes.c_char.in_dll(cf, "kCFTypeArrayCallBacks"))
    values = (ctypes.c_void_p * len(items))(*items)
    return cf.CFArrayCreate(None, values, len(items), callbacks)


class ImageJobError(Exception):
    """A failed step. str(exc) is a short code such as ``image_tool_not_found``."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code = code
        self.detail = detail


def _wait(fn: Callable[[], Any], timeout: float, step: float = 0.25) -> Any:
    deadline = time.monotonic() + timeout
    while True:
        value = fn()
        if value or time.monotonic() >= deadline:
            return value
        time.sleep(step)



class FilePanel:
    def __init__(self, br: Any, pid: int, log: Callable[[str], None] | None = None) -> None:
        self.br = br
        self.pid = pid
        self.log = log or (lambda _msg: None)
        self.prompt_head = ""
        self.prompt_lines: set[str] = set()

    def _s(self, el: int, attr: str) -> str:
        return self.br._get_str(el, attr)

    def _app(self) -> int:
        return self.br._app_el(self.pid, 3.0)

    def _release(self, *els: int | None) -> None:
        for el in els:
            if el:
                self.br.cf.CFRelease(el)

    def _find(self, root: int, pred: Callable[[int, str], bool], depth: int = 40,
              nodes: int = 6000, skip_menubar: bool = False) -> int | None:
        """First matching descendant (retained). Walks the whole tree, optionally skipping the menu bar."""
        br, found = self.br, [None]
        arr_tid = br.cf.CFArrayGetTypeID()
        count = [0]

        def rec(el: int, d: int) -> bool:
            if d > depth or count[0] >= nodes:
                return False
            count[0] += 1
            role = self._s(el, "AXRole")
            if skip_menubar and role == "AXMenuBar":
                return False
            if pred(el, role):
                br.cf.CFRetain(el)
                found[0] = el
                return True
            ch = br._copy_attr(el, "AXChildren")
            if not ch:
                return False
            try:
                if br.cf.CFGetTypeID(ch) != arr_tid:
                    return False
                for i in range(min(int(br.cf.CFArrayGetCount(ch)), 300)):
                    if rec(int(br.cf.CFArrayGetValueAtIndex(ch, i)), d + 1):
                        return True
            finally:
                br.cf.CFRelease(ch)
            return False

        rec(root, 0)
        return found[0]

    def _all(self, root: int, pred: Callable[[int, str], bool], depth: int = 40, nodes: int = 6000) -> list[int]:
        """All matching descendants (retained), in tree order."""
        out: list[int] = []

        def visit(el: int, role: str) -> bool:
            if pred(el, role):
                self.br.cf.CFRetain(el)
                out.append(el)
            return False

        self._find(root, visit, depth=depth, nodes=nodes, skip_menubar=True)
        return out

    def _require_background(self) -> None:
        from .bridge_ax import is_screen_locked
        if is_screen_locked() or self.br.is_frontmost(self.pid):
            raise ImageJobError("gemini_in_use")

    def _press(self, el: int, action: str = "AXPress") -> None:
        self._require_background()
        if self.br.perform_action(el, action) != 0:
            raise ImageJobError("ax_press_failed", action)

    def _button(self, root: int, descs: Iterable[str]) -> int | None:
        names = tuple(descs)
        return self._find(root, lambda el, r: r == "AXButton" and (
            self._s(el, "AXDescription").strip() in names or self._s(el, "AXTitle").strip() in names),
            skip_menubar=True)

    def _menu_item(self, app: int, titles: Iterable[str], prefix: bool = False) -> int | None:
        names = tuple(titles)

        def match(el: int, r: str) -> bool:
            if r != "AXMenuItem":
                return False
            t = self._s(el, "AXTitle").strip()
            return t.startswith(names) if prefix else t in names

        return self._find(app, match, skip_menubar=True)

    def _menu_host(self, trigger: int) -> int | None:
        """Gemini puts an open SwiftUI menu on the trigger's nearest hosting view."""
        parent = self.br._copy_attr(trigger, "AXParent")
        for _ in range(8):
            if not parent:
                return None
            if self._s(parent, "AXSubrole") == "AXHostingView":
                return parent
            old = parent
            parent = self.br._copy_attr(old, "AXParent")
            self._release(old)
        self._release(parent)
        return None

    def _local_menu_item(self, host: int, titles: tuple[str, ...], prefix: bool) -> int | None:
        # The menu is usually the last child. Walking the whole chat here can keep
        # an always-on-top menu over another app for several seconds.
        children = self._children(host)
        try:
            for menu in reversed(children):
                if self._s(menu, "AXRole") != "AXMenu":
                    continue
                items = self._children(menu)
                try:
                    for item in items:
                        if self._s(item, "AXRole") != "AXMenuItem":
                            continue
                        title = self._s(item, "AXTitle").strip()
                        matches = title.startswith(titles) if prefix else title in titles
                        if matches:
                            self.br.cf.CFRetain(item)
                            return item
                finally:
                    self._release(*items)
        finally:
            self._release(*children)
        return None

    def _choose_menu(self, app: int, trigger: int, titles: tuple[str, ...], error: str,
                     *, context: bool = False) -> None:
        self._require_background()
        host = self._menu_host(trigger)
        try:
            for attempt in range(2):
                if host:
                    item = self._local_menu_item(host, titles, context)
                else:
                    item = self._menu_item(app, titles, prefix=context)
                if item and attempt == 0:
                    self._release(item)
                    raise ImageJobError("gemini_in_use")
                if not item:
                    self._require_background()
                    if context:
                        # AXShowMenu can block until the menu closes. Only shorten the
                        # timeout on this card, then confirm by finding the menu item.
                        timeout = self.br.ax.AXUIElementSetMessagingTimeout
                        timeout(trigger, 0.005)
                        try:
                            self.br.perform_action(trigger, "AXShowMenu")
                        finally:
                            timeout(trigger, 0.0)
                    else:
                        self._press(trigger)
                    if host:
                        item = _wait(lambda: self._local_menu_item(host, titles, context), 0.25, 0.005)
                    if not item:
                        item = _wait(lambda: self._menu_item(app, titles, prefix=context), 3 + 2 * attempt)
                if item:
                    try:
                        self._press(item)
                    finally:
                        self._release(item)
                    return
            raise ImageJobError(error, titles[0])
        finally:
            self._release(host)

    def _window(self, app: int, ident: str) -> int | None:
        return self._find(app, lambda el, r: r == "AXWindow" and self._s(el, "AXIdentifier") == ident, depth=1)

    def _main(self, app: int) -> int:
        win = self.br._find_main_window(app)
        if not win:
            raise ImageJobError("no_main_window")
        return win

    def _rows(self, outline: int) -> list[int]:
        return self._children(outline, "AXRows")

    def _children(self, el: int, attr: str = "AXChildren") -> list[int]:
        cf = self.br.cf
        ref = self.br._copy_attr(el, attr)
        if not ref:
            return []
        try:
            if cf.CFGetTypeID(ref) != cf.CFArrayGetTypeID():
                return []
            rows = [int(cf.CFArrayGetValueAtIndex(ref, i)) for i in range(int(cf.CFArrayGetCount(ref)))]
            for r in rows:
                cf.CFRetain(r)
            return rows
        finally:
            cf.CFRelease(ref)

    def _row_texts(self, row: int) -> list[str]:
        return self.br._collect_texts(row, max_depth=4)

    def _select_row(self, outline: int, text: str) -> bool:
        rows = self._rows(outline)
        try:
            for r in rows:
                if text in self._row_texts(r):
                    self._require_background()
                    return self.br.ax.AXUIElementSetAttributeValue(r, self.br._attr("AXSelected"), self.br._k_true) == 0
            return False
        finally:
            self._release(*rows)

    def _outline(self, root: int, *names: str) -> int | None:
        return self._find(root, lambda el, r: r == "AXOutline" and (
            self._s(el, "AXDescription") in names or self._s(el, "AXIdentifier") in names))

    def _cancel_panel(self, panel: int) -> None:
        if self.br.is_frontmost(self.pid):
            return
        btn = self._find(panel, lambda el, r: self._s(el, "AXIdentifier") == "CancelButton")
        if btn:
            try:
                if not self.br.is_frontmost(self.pid):
                    self.br.perform_action(btn, "AXPress")
            finally:
                self._release(btn)

    @contextlib.contextmanager
    def _file_panel(self, app: int, ident: str, trigger: Callable[[], None]) -> Iterator[int]:
        """Only move, edit or cancel the specific panel opened by this operation."""
        self._require_background()
        if self._window_present(app, "open-panel") or self._window_present(app, "save-panel"):
            raise ImageJobError("gemini_in_use")
        was_hidden = self.br.is_hidden(self.pid)
        trigger()
        panel = _wait(lambda: self._window(app, ident), 10, 0.01)
        if not panel:
            raise ImageJobError("file_panel_not_opened" if ident == "open-panel" else "save_panel_not_opened")
        try:
            self._require_background()
            self._tuck(app, panel)
            yield panel
        except Exception:
            self._cancel_panel(panel)
            raise
        finally:
            self._release(panel)
            self._restore_hidden(app, was_hidden, ident)

    def _restore_hidden(self, app: int, was_hidden: bool, ident: str) -> None:
        # AppKit can unhide Gemini when presenting a file panel. Hiding the
        # panel itself removes its controls from AX and can leave it stuck.
        if not was_hidden or self.br.is_frontmost(self.pid) or self.br.is_hidden(self.pid):
            return
        if _wait(lambda: not self._window_present(app, ident), 1.0, 0.05):
            if not self.br.is_frontmost(self.pid):
                self.br.set_hidden(self.pid, True)

    def _attachment_names(self, win: int) -> list[str]:
        """File names of the composer's attachments, in display order (the name is the chip's AXHelp)."""
        def chip(el, role):
            if role == "AXButton":
                return self._s(el, "AXDescription") in ATTACHMENT_PREVIEW_DESCS
            # Documents are plain filename labels in the composer's chip strip.
            # A video's duration label also has AXHelp, but its value differs.
            if role != "AXStaticText":
                return False
            name = self._s(el, "AXHelp")
            if not name or name != self._s(el, "AXValue"):
                return False
            parent = self.br._copy_attr(el, "AXParent")
            try:
                return bool(parent and self._s(parent, "AXRole") == "AXScrollArea")
            finally:
                self._release(parent)

        els = self._all(win, chip)
        try:
            return [self._s(el, "AXHelp") for el in els]
        finally:
            self._release(*els)

    def _attachment_count(self, win: int) -> int:
        return len(self._attachment_names(win))

    def _choose_attach_item(self, app: int, win: int, titles: tuple[str, ...]) -> None:
        attach = self._button(win, ATTACH_DESCS)
        if not attach:
            raise ImageJobError("attach_button_not_found")
        try:
            self._choose_menu(app, attach, titles, "attach_menu_item_not_found")
        finally:
            self._release(attach)

    def _current_attachments(self) -> list[str]:
        app = self._app()
        try:
            win = self._main(app)
            try:
                return self._attachment_names(win)
            finally:
                self._release(win)
        finally:
            self._release(app)

    def attach_files(self, staged: list[Path]) -> None:
        """Attach files that sit directly in ~/Downloads through ONE open panel.

        Selecting every file at once means the system file panel shows up once per job
        instead of once per reference image. Falls back to one panel per file if the
        multi-selection is refused."""
        if not staged:
            return
        app = self._app()
        try:
            win = self._main(app)
            try:
                before = self._attachment_count(win)

                def open_files() -> None:
                    self._choose_attach_item(app, win, FILE_ITEM_TITLES)

                with self._file_panel(app, "open-panel", open_files) as panel:
                    side = self._outline(panel, *SIDEBAR_DESCS)
                    if not side:
                        raise ImageJobError("file_panel_sidebar_not_found")
                    try:
                        if not any(self._select_row(side, label) for label in DOWNLOADS_LABELS):
                            raise ImageJobError("file_panel_downloads_not_found")
                    finally:
                        self._release(side)
                    names = [f.name for f in staged]

                    def pick() -> bool:
                        lv = self._outline(panel, "ListView", "列表视图", "list view")
                        if not lv:
                            return False
                        try:
                            return self._select_rows(lv, names)
                        finally:
                            self._release(lv)

                    if not _wait(pick, 8, 0.4):
                        if len(staged) > 1:
                            raise _MultiSelectRefused()
                        raise ImageJobError("file_panel_file_not_found", staged[0].name)
                    time.sleep(0.4)
                    open_btn = self._find(panel, lambda el, r: r == "AXButton" and (
                        self._s(el, "AXIdentifier") == "OKButton" or self._s(el, "AXTitle") in OPEN_TITLES))
                    if not open_btn or not _wait(lambda: self.br._get_bool(open_btn, "AXEnabled", False), 3):
                        self._release(open_btn)
                        raise ImageJobError("file_panel_open_disabled")
                    try:
                        self._press(open_btn)
                    finally:
                        self._release(open_btn)
                want = before + len(staged)
                if not _wait(lambda: self._attachment_count(win) >= want, 20 + 5 * len(staged), 0.5):
                    raise ImageJobError("ref_attach_failed", ", ".join(f.name for f in staged))
            finally:
                self._release(win)
        except _MultiSelectRefused:
            if not _wait(lambda: not self._window_present(app, "open-panel"), 3):
                raise ImageJobError("file_panel_not_closed")
            for f in staged:
                self.attach_files([f])
        finally:
            self._release(app)

    def _tuck(self, app: int, panel: int) -> None:
        """Push a file panel into the bottom-left corner. macOS keeps a ~40 pt sliver on screen,
        but the panel no longer covers the user's work. Not remembered for the next panel."""
        try:
            ax = self.br.ax
            ax.AXValueCreate.restype = ctypes.c_void_p
            ax.AXValueCreate.argtypes = [ctypes.c_int, ctypes.c_void_p]
            pt = _CGPoint(-100000.0, 100000.0)
            val = ax.AXValueCreate(1, ctypes.byref(pt))  # kAXValueCGPointType
            if val:
                try:
                    # AppKit animates AXPosition when enhanced accessibility is
                    # enabled. Restore Gemini's own flag even if the panel vanishes.
                    attr = self.br._attr("AXEnhancedUserInterface")
                    enhanced = self.br._get_bool(app, "AXEnhancedUserInterface")
                    try:
                        if enhanced:
                            ax.AXUIElementSetAttributeValue(app, attr, self.br._k_false)
                        ax.AXUIElementSetAttributeValue(panel, self.br._attr("AXPosition"), val)
                    finally:
                        if enhanced:
                            ax.AXUIElementSetAttributeValue(app, attr, self.br._k_true)
                finally:
                    self.br.cf.CFRelease(val)
        except Exception:
            pass  # cosmetic only

    def _window_present(self, app: int, ident: str) -> bool:
        w = self._window(app, ident)
        self._release(w)
        return w is not None

    def _select_rows(self, outline: int, names: list[str]) -> bool:
        """Select exactly the rows whose texts contain each name; True if all were found and selected."""
        rows = self._rows(outline)
        try:
            chosen = []
            for name in names:
                hit = next((r for r in rows if name in self._row_texts(r)), None)
                if hit is None:
                    return False
                chosen.append(hit)
            self._require_background()
            if len(chosen) == 1:
                if self.br.ax.AXUIElementSetAttributeValue(chosen[0], self.br._attr("AXSelected"), self.br._k_true) != 0:
                    return False
                selected = self._children(outline, "AXSelectedRows")
                try:
                    return len(selected) == 1 and names[0] in self._row_texts(selected[0])
                finally:
                    self._release(*selected)
            arr = _cf_array(self.br.cf, chosen)
            try:
                if self.br.ax.AXUIElementSetAttributeValue(outline, self.br._attr("AXSelectedRows"), arr) != 0:
                    return False
            finally:
                self.br.cf.CFRelease(arr)
            sel = self.br._copy_attr(outline, "AXSelectedRows")
            if not sel:
                return False
            try:
                return int(self.br.cf.CFArrayGetCount(sel)) == len(chosen)
            finally:
                self.br.cf.CFRelease(sel)
        finally:
            self._release(*rows)
