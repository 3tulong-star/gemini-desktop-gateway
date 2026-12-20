"""Selected macOS Accessibility helpers from gemini-task-bridge (MIT).
Copyright (c) 2026 xsj0413abc-ui. See vendor/LICENSE and NOTICE.md.
"""
from __future__ import annotations

import ctypes
import ctypes.util
import re
import sys
import time
from typing import Any, Callable


NEW_CHAT_TITLES = frozenset({"新对话", "New chat", "New Chat", ""})
CHROME_TEXTS = frozenset({
    "Gemini 是 AI，可能会出错。",
    "Gemini is AI and can make mistakes.",
    "问问 Gemini",
    "分配任务",
    "描述任务",
    "Ask Gemini",
    "Assign a task",
    "Describe a task",
    "Message Gemini",
    "附加",
    "共享屏幕",
    "使用麦克风",
    "Speak to Window",
    "对话",
    "任务",
    "Chat",
    "Task",
    "Folders",
    "文件夹",
    "拷贝",
    "Copy",
    "Copy response",
    "提交",
    "Submit",
    "Send",
    "停止回答",
    "停止",
    "Stop",
    "Stop response",
    "What’s next?",
    "What's next?",
    "接下来做什么？",
    "Tag me in! What’s next?",
    "Tag me in! What's next?",
    "Gemini",
})

CONFIRMATION_CARD_IDS = (
    "ActionCardRemyConfirmationCard",
    "ActionCardRemyElicitationCard",
    "AgentWaitingForInputRow",
    "InlineConfirmationSlotView",
    "tab_stop_Continue",
)

def normalize_window_title(raw: str) -> str:
    """Strip Gemini desktop window prefix and whitespace."""
    text = (raw or "").strip()
    if text == "Gemini":
        return ""
    for prefix in ("Gemini - ", "Gemini — ", "Gemini – ", "Gemini: "):
        if text.startswith(prefix):
            return text[len(prefix):].strip()
    return text


def _load_frameworks() -> tuple[Any, Any, Any]:
    cf_path = ctypes.util.find_library("CoreFoundation") or "/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation"
    ax_path = ctypes.util.find_library("ApplicationServices") or "/System/Library/Frameworks/ApplicationServices.framework/ApplicationServices"
    cg_path = ctypes.util.find_library("CoreGraphics") or "/System/Library/Frameworks/CoreGraphics.framework/CoreGraphics"
    cf = ctypes.cdll.LoadLibrary(cf_path)
    ax = ctypes.cdll.LoadLibrary(ax_path)
    try:
        cg = ctypes.cdll.LoadLibrary(cg_path)
    except OSError:
        cg = None

    cf.CFStringCreateWithCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_uint32]
    cf.CFStringCreateWithCString.restype = ctypes.c_void_p
    cf.CFStringGetLength.argtypes = [ctypes.c_void_p]
    cf.CFStringGetLength.restype = ctypes.c_long
    cf.CFStringGetMaximumSizeForEncoding.argtypes = [ctypes.c_long, ctypes.c_uint32]
    cf.CFStringGetMaximumSizeForEncoding.restype = ctypes.c_long
    cf.CFStringGetCString.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_long, ctypes.c_uint32]
    cf.CFStringGetCString.restype = ctypes.c_bool
    cf.CFGetTypeID.argtypes = [ctypes.c_void_p]
    cf.CFGetTypeID.restype = ctypes.c_ulong
    cf.CFStringGetTypeID.restype = ctypes.c_ulong
    cf.CFArrayGetTypeID.restype = ctypes.c_ulong
    cf.CFArrayGetCount.argtypes = [ctypes.c_void_p]
    cf.CFArrayGetCount.restype = ctypes.c_long
    cf.CFArrayGetValueAtIndex.argtypes = [ctypes.c_void_p, ctypes.c_long]
    cf.CFArrayGetValueAtIndex.restype = ctypes.c_void_p
    cf.CFBooleanGetTypeID.restype = ctypes.c_ulong
    cf.CFBooleanGetValue.argtypes = [ctypes.c_void_p]
    cf.CFBooleanGetValue.restype = ctypes.c_bool
    cf.CFDictionaryGetTypeID.restype = ctypes.c_ulong
    cf.CFDictionaryGetValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    cf.CFDictionaryGetValue.restype = ctypes.c_void_p
    cf.CFNumberGetTypeID.restype = ctypes.c_ulong
    cf.CFNumberGetValue.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p]
    cf.CFNumberGetValue.restype = ctypes.c_bool
    cf.CFRetain.argtypes = [ctypes.c_void_p]
    cf.CFRetain.restype = ctypes.c_void_p
    cf.CFRelease.argtypes = [ctypes.c_void_p]

    ax.AXIsProcessTrusted.restype = ctypes.c_bool
    ax.AXUIElementCreateApplication.argtypes = [ctypes.c_int32]
    ax.AXUIElementCreateApplication.restype = ctypes.c_void_p
    ax.AXUIElementSetMessagingTimeout.argtypes = [ctypes.c_void_p, ctypes.c_float]
    ax.AXUIElementSetMessagingTimeout.restype = ctypes.c_int32
    ax.AXUIElementCopyAttributeValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    ax.AXUIElementCopyAttributeValue.restype = ctypes.c_int32
    ax.AXUIElementSetAttributeValue.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.c_void_p]
    ax.AXUIElementSetAttributeValue.restype = ctypes.c_int32
    ax.AXUIElementCopyActionNames.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
    ax.AXUIElementCopyActionNames.restype = ctypes.c_int32
    ax.AXUIElementPerformAction.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    ax.AXUIElementPerformAction.restype = ctypes.c_int32

    if cg is not None and hasattr(cg, "CGSessionCopyCurrentDictionary"):
        cg.CGSessionCopyCurrentDictionary.argtypes = []
        cg.CGSessionCopyCurrentDictionary.restype = ctypes.c_void_p

    return cf, ax, cg


def is_ax_trusted() -> bool:
    if sys.platform != "darwin":
        return False
    try:
        _, ax, _ = _load_frameworks()
        return bool(ax.AXIsProcessTrusted())
    except Exception:
        return False


def is_screen_locked() -> bool:
    if sys.platform != "darwin":
        return False
    try:
        cf, _, cg = _load_frameworks()
        if cg is None or not hasattr(cg, "CGSessionCopyCurrentDictionary"):
            return False
        d = cg.CGSessionCopyCurrentDictionary()
        if not d:
            return False
        try:
            k = cf.CFStringCreateWithCString(None, b"CGSSessionScreenIsLocked", 0x08000100)
            if not k:
                return False
            try:
                val = cf.CFDictionaryGetValue(d, k)
                if not val:
                    return False
                tid = cf.CFGetTypeID(val)
                if tid == cf.CFBooleanGetTypeID():
                    return bool(cf.CFBooleanGetValue(val))
                if tid == cf.CFNumberGetTypeID():
                    num = ctypes.c_int(0)
                    if cf.CFNumberGetValue(val, 9, ctypes.byref(num)):  # kCFNumberIntType = 9
                        return num.value != 0
                return False
            finally:
                cf.CFRelease(k)
        finally:
            cf.CFRelease(d)
    except Exception:
        return False


def pick_main_window_index(candidates: list[dict[str, Any]]) -> int | None:
    """Pick the real Gemini Omnichat window index, ignoring search popups (title=='') and dialogs."""
    best_p2: int | None = None
    best_p3: int | None = None
    best_p4: int | None = None
    for idx, c in enumerate(candidates):
        if c.get("role") != "AXWindow" or c.get("is_minichat"):
            continue
        sub = str(c.get("subrole") or "")
        title = str(c.get("title") or "").strip()
        if sub == "AXStandardWindow" and title.startswith("Gemini"):
            return idx
        if sub == "AXStandardWindow" and title:
            if best_p2 is None:
                best_p2 = idx
        elif sub != "AXDialog" and title:
            if best_p3 is None:
                best_p3 = idx
        elif sub == "AXStandardWindow" and best_p4 is None:
            best_p4 = idx
    return best_p2 if best_p2 is not None else (best_p3 if best_p3 is not None else best_p4)


class MacOSAXBridge:
    """Thread-safe CoreFoundation/ApplicationServices AX wrapper for Gemini.app."""

    _K_CF_STRING_UTF8 = 0x08000100
    _MAX_NODES = 1400
    _MAX_DEPTH = 24
    _singleton: "MacOSAXBridge | None" = None

    def __init__(self) -> None:
        if sys.platform != "darwin":
            raise RuntimeError("macos_only")
        self.cf, self.ax, self.cg = _load_frameworks()
        self._attrs = {
            name: self._cfstr(name)
            for name in (
                "AXWindows",
                "AXChildren",
                "AXRows",
                "AXRole",
                "AXSubrole",
                "AXIdentifier",
                "AXDescription",
                "AXTitle",
                "AXValue",
                "AXFocused",
                "AXEnabled",
                "AXSelected",
                "AXFrontmost",
                "AXHidden",
                "AXMenuBar",
                "AXSheets",
                "AXPress",
                "AXCancel",
                "AXShowMenu",
            )
        }
        self._k_true = ctypes.c_void_p.in_dll(self.cf, "kCFBooleanTrue").value
        self._k_false = ctypes.c_void_p.in_dll(self.cf, "kCFBooleanFalse").value


    def _cfstr(self, text: str) -> int:
        ref = self.cf.CFStringCreateWithCString(None, text.encode("utf-8"), self._K_CF_STRING_UTF8)
        if not ref:
            raise RuntimeError("CFStringCreateWithCString_failed")
        return int(ref)


    def _attr(self, name: str) -> int:
        if name in self._attrs:
            return self._attrs[name]
        ref = self._cfstr(name)
        self._attrs[name] = ref
        return ref


    def _copy_attr(self, el: int, name: str) -> int | None:
        out = ctypes.c_void_p()
        err = int(self.ax.AXUIElementCopyAttributeValue(el, self._attr(name), ctypes.byref(out)))
        if err != 0 or not out.value:
            return None
        return int(out.value)


    def _get_str(self, el: int, name: str) -> str:
        ref = self._copy_attr(el, name)
        if not ref:
            return ""
        try:
            if self.cf.CFGetTypeID(ref) != self.cf.CFStringGetTypeID():
                return ""
            length = int(self.cf.CFStringGetLength(ref))
            cap = max(64, int(self.cf.CFStringGetMaximumSizeForEncoding(length, self._K_CF_STRING_UTF8)) + 1)
            buf = ctypes.create_string_buffer(cap)
            if self.cf.CFStringGetCString(ref, buf, cap, self._K_CF_STRING_UTF8):
                return buf.value.decode("utf-8", errors="replace")
            return ""
        finally:
            self.cf.CFRelease(ref)


    def _get_bool(self, el: int, name: str, default: bool = False) -> bool:
        ref = self._copy_attr(el, name)
        if not ref:
            return default
        try:
            if self.cf.CFGetTypeID(ref) == self.cf.CFBooleanGetTypeID():
                return bool(self.cf.CFBooleanGetValue(ref))
            return default
        finally:
            self.cf.CFRelease(ref)


    def perform_action(self, el: int, action: str = "AXPress") -> int:
        return int(self.ax.AXUIElementPerformAction(el, self._attr(action)))


    def _app_el(self, pid: int, timeout_s: float = 1.5) -> int:
        app_el = int(self.ax.AXUIElementCreateApplication(int(pid)))
        self.ax.AXUIElementSetMessagingTimeout(app_el, float(timeout_s))
        return app_el


    def _is_minichat_window(self, win_el: int) -> bool:
        sub = self._get_str(win_el, "AXSubrole")
        ident = self._get_str(win_el, "AXIdentifier").lower()
        title = self._get_str(win_el, "AXTitle").lower()
        if sub == "AXSystemDialog":
            return True
        if "minichat" in ident or "mini chat" in title or "迷你对话" in title:
            return True
        return False


    def _find_main_window(self, app_el: int) -> int | None:
        wins_ref = self._copy_attr(app_el, "AXWindows")
        if not wins_ref:
            return None
        try:
            if self.cf.CFGetTypeID(wins_ref) != self.cf.CFArrayGetTypeID():
                return None
            count = int(self.cf.CFArrayGetCount(wins_ref))
            win_handles: list[int] = []
            candidates: list[dict[str, Any]] = []
            for i in range(count):
                w = int(self.cf.CFArrayGetValueAtIndex(wins_ref, i))
                win_handles.append(w)
                candidates.append({
                    "role": self._get_str(w, "AXRole"),
                    "subrole": self._get_str(w, "AXSubrole"),
                    "title": self._get_str(w, "AXTitle"),
                    "is_minichat": self._is_minichat_window(w),
                })
            chosen_idx = pick_main_window_index(candidates)
            if chosen_idx is not None:
                w = win_handles[chosen_idx]
                self.cf.CFRetain(w)
                return w
            return None
        finally:
            self.cf.CFRelease(wins_ref)


    def _walk(
        self,
        root_el: int,
        visitor: Callable[[int, str], bool],
        *,
        skip_outline: bool = True,
        max_depth: int | None = None,
        max_nodes: int | None = None,
    ) -> None:
        visited = 0
        depth_limit = self._MAX_DEPTH if max_depth is None else max_depth
        node_limit = self._MAX_NODES if max_nodes is None else max_nodes
        arr_tid = self.cf.CFArrayGetTypeID()

        def _rec(el: int, depth: int) -> bool:
            nonlocal visited
            if depth > depth_limit or visited >= node_limit:
                return False
            visited += 1
            role = self._get_str(el, "AXRole")
            if skip_outline and role == "AXOutline":
                return False
            if visitor(el, role):
                return True
            ch_ref = self._copy_attr(el, "AXChildren")
            if ch_ref:
                try:
                    if self.cf.CFGetTypeID(ch_ref) == arr_tid:
                        n = int(self.cf.CFArrayGetCount(ch_ref))
                        for idx in range(min(n, 200)):
                            child = int(self.cf.CFArrayGetValueAtIndex(ch_ref, idx))
                            if _rec(child, depth + 1):
                                return True
                finally:
                    self.cf.CFRelease(ch_ref)
            return False

        _rec(root_el, 0)


    def _find_element(
        self,
        root_el: int,
        predicate: Callable[[int, str], bool],
        *,
        skip_outline: bool = True,
        max_depth: int | None = None,
    ) -> int | None:
        found: int | None = None

        def _visit(el: int, role: str) -> bool:
            nonlocal found
            if predicate(el, role):
                self.cf.CFRetain(el)
                found = el
                return True
            return False

        self._walk(root_el, _visit, skip_outline=skip_outline, max_depth=max_depth)
        return found


    def is_frontmost(self, pid: int) -> bool:
        """Treat a missing or unreadable AXFrontmost as the user being in Gemini."""
        app_el = self._app_el(pid)
        try:
            return self._get_bool(app_el, "AXFrontmost", True)
        finally:
            self.cf.CFRelease(app_el)


    def get_window_title(self, pid: int) -> str | None:
        app_el = self._app_el(pid)
        try:
            win = self._find_main_window(app_el)
            if not win:
                return None
            try:
                return normalize_window_title(self._get_str(win, "AXTitle"))
            finally:
                self.cf.CFRelease(win)
        finally:
            self.cf.CFRelease(app_el)


    def _find_composer(self, win_el: int) -> int | None:
        def _is_named(el: int, role: str) -> bool:
            if role != "AXTextArea":
                return False
            desc = self._get_str(el, "AXDescription").lower()
            return any(tok in desc for tok in (
                "问问 gemini", "分配任务", "描述任务", "接下来做什么",
                "ask gemini", "assign a task", "describe a task", "message gemini",
                "what’s next", "what's next",
            ))

        ta = self._find_element(win_el, _is_named, skip_outline=True, max_depth=12)
        if ta is not None:
            return ta
        return self._find_element(win_el, lambda _el, r: r == "AXTextArea", skip_outline=True, max_depth=12)


    def _is_send_button(self, el: int, role: str) -> bool:
        if role != "AXButton":
            return False
        ident = self._get_str(el, "AXIdentifier").strip()
        if ident in ("mic_button", "stc_button", "sidebar_toggle", "sidebar_header_search", "tempChat_button", "collapse_button", "tab_stop_model_selector"):
            return False
        if ident == "send_button":
            return self._get_bool(el, "AXEnabled", True)
        desc = self._get_str(el, "AXDescription").strip().lower()
        title = self._get_str(el, "AXTitle").strip().lower()
        if desc in ("提交", "发送", "submit", "send", "send message") or title in ("提交", "发送", "submit", "send", "send message"):
            return self._get_bool(el, "AXEnabled", True)
        return False


    def _is_stop_element(self, el: int, role: str) -> bool:
        if role != "AXButton":
            return False
        ident = self._get_str(el, "AXIdentifier").strip()
        if ident in ("stop_button", "AGENT_WORK_PANE_STOP_BUTTON"):
            return True
        desc = self._get_str(el, "AXDescription").strip().lower()
        title = self._get_str(el, "AXTitle").strip().lower()
        label = f"{title} {desc}".strip()
        return (
            desc in ("停止", "停止回答", "stop", "stop response", "stop generating")
            or title in ("停止", "停止回答", "stop", "stop response", "stop generating")
            or "停止回答" in label
            or "stop response" in label
            or "stop generating" in label
        )


    def _has_stop_button(self, win_el: int) -> bool:
        stop_el = self._find_element(win_el, self._is_stop_element, skip_outline=True, max_depth=14)
        if stop_el is not None:
            self.cf.CFRelease(stop_el)
            return True
        return False


    def write_prompt_and_submit(self, pid: int, prompt_text: str, *, upload=False) -> tuple[bool, str]:
        """Inject prompt directly via AXValue and press submit without touching clipboard or focus."""
        if not prompt_text or not prompt_text.strip():
            return False, "empty_prompt"
        app_el = self._app_el(pid)
        try:
            win = self._find_main_window(app_el)
            if not win:
                return False, "no_main_window"
            try:
                ta = self._find_composer(win)
                if ta is None:
                    return False, "composer_not_found"
                try:
                    # While the user owns the window there is no usable automation
                    # target. Return a known pre-submit reason so dispatch can retry.
                    if self.is_frontmost(pid):
                        return False, "no_main_window"
                    draft = self._get_str(ta, "AXValue")
                    if draft.strip() and draft != prompt_text:
                        return False, "ax_value_verify_failed"
                    self.ax.AXUIElementSetAttributeValue(ta, self._attr("AXFocused"), self._k_true)
                    # Set the text once. Setting AXValue replaces the whole draft, and each extra
                    # text change while Gemini is redrawing can freeze its UI (seen on 1.147).
                    cf_prompt = self._cfstr(prompt_text)
                    try:
                        err = int(self.ax.AXUIElementSetAttributeValue(ta, self._attr("AXValue"), cf_prompt))
                    finally:
                        self.cf.CFRelease(cf_prompt)
                    if err != 0:
                        return False, "ax_set_value_failed"
                    actual = self._get_str(ta, "AXValue")
                    if actual != prompt_text:
                        return False, "ax_value_verify_failed"
                finally:
                    self.cf.CFRelease(ta)

                # Wait up to 1.5s for send button to become enabled.
                # Distinguish "never attempted AXPress" from "AXPress invoked with uncertain outcome".
                sent = False
                press_attempted = False
                btn_deadline = time.monotonic() + (90 if upload else 1.5)
                while time.monotonic() < btn_deadline:
                    btn = self._find_element(win, self._is_send_button, skip_outline=True, max_depth=14)
                    if btn is not None and upload and not self._get_bool(btn, "AXEnabled", False):
                        self.cf.CFRelease(btn)
                        btn = None
                    if btn is not None:
                        try:
                            if self.is_frontmost(pid):
                                return False, "no_main_window"
                            current = self._find_composer(win)
                            if not current:
                                return False, "composer_not_found"
                            try:
                                if self._get_str(current, "AXValue") != prompt_text:
                                    return False, "ax_value_verify_failed"
                            finally:
                                self.cf.CFRelease(current)
                            if self.is_frontmost(pid):
                                return False, "no_main_window"
                            from .file_panel import FilePanel
                            if FilePanel(self, pid)._attachment_names(win) != (upload or []):
                                return False, "attachment_mismatch"
                            if self.is_frontmost(pid) or is_screen_locked():
                                return False, "no_main_window"
                            press_attempted = True
                            rc_press = int(self.perform_action(btn, "AXPress"))
                        finally:
                            self.cf.CFRelease(btn)
                        if rc_press == 0:
                            sent = True
                            break
                        return False, "submit_press_uncertain"
                    time.sleep(0.05)

                if not sent:
                    return False, ("submit_press_uncertain" if press_attempted else "send_button_not_found_or_disabled")

                # Confirm submission took effect
                verify_deadline = time.monotonic() + 2.0
                while time.monotonic() < verify_deadline:
                    if self._has_stop_button(win):
                        return True, "submitted_stop_visible"
                    ta2 = self._find_composer(win)
                    if ta2 is not None:
                        try:
                            cur_val = self._get_str(ta2, "AXValue").strip()
                            if cur_val in (
                                "", "问问 Gemini", "分配任务", "描述任务", "接下来做什么？",
                                "Ask Gemini", "Assign a task", "Describe a task", "Message Gemini",
                                "What’s next?", "What's next?",
                            ):
                                return True, "submitted_composer_cleared"
                        finally:
                            self.cf.CFRelease(ta2)
                    time.sleep(0.06)
                return False, "submit_unconfirmed"
            finally:
                self.cf.CFRelease(win)
        finally:
            self.cf.CFRelease(app_el)


    def press_new_chat(self, pid: int, timeout_s: float = 2.0) -> bool:
        if self.is_frontmost(pid):
            return False
        app_el = self._app_el(pid)
        try:
            win = self._find_main_window(app_el)
            triggered = False
            if win is not None:
                try:
                    btn = self._find_element(
                        win,
                        lambda el, r: (
                            r == "AXButton"
                            and (
                                self._get_str(el, "AXDescription").strip() in ("发起新对话", "New chat", "New Chat")
                                or self._get_str(el, "AXTitle").strip() in ("发起新对话", "New chat", "New Chat")
                                or self._get_str(el, "AXIdentifier").strip().lower() in ("new-chat", "new_chat", "actions_bar_new_chat")
                            )
                        ),
                        skip_outline=False,
                        max_depth=10,
                    )
                    if btn is not None:
                        try:
                            if self.is_frontmost(pid):
                                return False
                            if not self._get_bool(btn, "AXEnabled", True):
                                return True
                            triggered = self.perform_action(btn, "AXPress") == 0
                        finally:
                            self.cf.CFRelease(btn)
                finally:
                    self.cf.CFRelease(win)

            if not triggered:
                if win is None or self.is_frontmost(pid):
                    return False
                mb = self._copy_attr(app_el, "AXMenuBar")
                if mb:
                    try:
                        item = self._find_element(
                            mb,
                            lambda el, r: r == "AXMenuItem" and self._get_str(el, "AXTitle").strip() in ("发起新对话", "New chat", "New Chat"),
                            skip_outline=False,
                            max_depth=4,
                        )
                        if item is not None:
                            try:
                                if not self._get_bool(item, "AXEnabled", True):
                                    return True
                                triggered = self.perform_action(item, "AXPress") == 0
                            finally:
                                self.cf.CFRelease(item)
                    finally:
                        self.cf.CFRelease(mb)
            if not triggered:
                return False
        finally:
            self.cf.CFRelease(app_el)

        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            title = self.get_window_title(pid)
            if title in NEW_CHAT_TITLES:
                return True
            time.sleep(0.06)
        return self.get_window_title(pid) in NEW_CHAT_TITLES


    def poll_conversation(self, pid: int) -> dict[str, Any]:
        app_el = self._app_el(pid)
        try:
            win = self._find_main_window(app_el)
            if not win:
                return {
                    "has_window": False,
                    "window_title": None,
                    "busy": False,
                    "confirmation_card": None,
                    "has_copy_button": False,
                    "chunks": [],
                    "text": "",
                }
            win_title = normalize_window_title(self._get_str(win, "AXTitle"))
            busy = False
            has_copy = False
            confirmation_card: str | None = None
            chunks: list[str] = []

            def _visit(el: int, role: str) -> bool:
                nonlocal busy, has_copy, confirmation_card
                if role in ("AXTextArea", "AXTextField", "AXSearchField", "AXMenuBar", "AXToolbar"):
                    return False
                ident = self._get_str(el, "AXIdentifier")
                desc = self._get_str(el, "AXDescription")
                title = self._get_str(el, "AXTitle")

                if ident:
                    if ident in ("stop_button", "AGENT_WORK_PANE_STOP_BUTTON"):
                        busy = True
                    for cid in CONFIRMATION_CARD_IDS:
                        if cid in ident:
                            confirmation_card = cid
                            break

                if self._is_stop_element(el, role):
                    busy = True
                    return False

                extract_text = False
                if role == "AXButton":
                    desc_l = desc.strip().lower()
                    title_l = title.strip().lower()
                    if ident == "copy-button" or desc_l in ("拷贝", "copy", "copy response") or title_l in ("拷贝", "copy", "copy response"):
                        has_copy = True
                    elif ident == "copy-button-copy-button" or ident.startswith("tab_stop_rich_image_card_"):
                        # A reply that carries an image is exposed as one image-card button whose
                        # description holds the reply text (including the DONE sentinel).
                        extract_text = True
                elif role in ("AXHeading", "AXStaticText", "AXWebArea"):
                    extract_text = True
                elif role == "AXGroup":
                    # Code blocks can be exposed only as an AXGroup with a text area.
                    if desc.lstrip().startswith("{") and '"request_id"' in desc and '"result"' in desc:
                        extract_text = True
                    val = self._get_str(el, "AXValue")
                    if val and ("Generating your response" in val or "正在生成回答" in val):
                        busy = True

                if extract_text:
                    ax_val = self._get_str(el, "AXValue")
                    if "[[T3_BRIDGE_" in desc or (desc and len(desc) > len(ax_val)):
                        val = desc
                    else:
                        val = ax_val or desc or title
                    val_s = (val or "").replace("￼", "").strip()  # drop image placeholders
                    if (
                        val_s
                        and val_s not in CHROME_TEXTS
                        and not val_s.endswith("，想聊点什么？")
                        and not val_s.startswith("Hi ")
                        and "what’s on your mind?" not in val_s
                        and "what's on your mind?" not in val_s
                    ):
                        if "Generating your response" in val_s or "正在生成回答" in val_s:
                            busy = True
                        if not chunks or chunks[-1] != val_s:
                            chunks.append(val_s)
                return False

            try:
                self._walk(win, _visit, skip_outline=True)
            finally:
                self.cf.CFRelease(win)

            return {
                "has_window": True,
                "window_title": win_title,
                "busy": busy,
                "confirmation_card": confirmation_card,
                "has_copy_button": has_copy,
                "chunks": chunks,
                "text": "\n".join(chunks),
            }
        finally:
            self.cf.CFRelease(app_el)

    def _collect_texts(self, root_el: int, max_depth: int = 3) -> list[str]:
        texts: list[str] = []

        def _visit(el: int, _role: str) -> bool:
            for attr in ("AXValue", "AXTitle", "AXDescription"):
                val = self._get_str(el, attr).strip()
                if val and val not in texts:
                    texts.append(val)
            return False

        self._walk(root_el, _visit, skip_outline=False, max_depth=max_depth, max_nodes=40)
        return texts

    def is_hidden(self, pid: int) -> bool:
        app_el = self._app_el(pid)
        try:
            return self._get_bool(app_el, "AXHidden", False)
        finally:
            self.cf.CFRelease(app_el)

    def set_hidden(self, pid: int, hidden: bool) -> bool:
        app_el = self._app_el(pid)
        try:
            flag = self._k_true if hidden else self._k_false
            return int(self.ax.AXUIElementSetAttributeValue(app_el, self._attr("AXHidden"), flag)) == 0
        finally:
            self.cf.CFRelease(app_el)
