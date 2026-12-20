"""Gemini.app Chat mode, one request per new conversation."""
import plistlib
import re
import subprocess
import sys
import time
from pathlib import Path

from . import media
from .vendor.bridge_ax import MacOSAXBridge, is_ax_trusted, is_screen_locked
from .core import ChatError, NEON, HYDROGEN, HELIUM, CARBON, MODELS, encode, digest, prompt, parse_answer

APP = Path("/Applications/Gemini.app")
MODEL_LABELS = {
    NEON: ("neon",), HYDROGEN: ("hydrogen", "氢"),
    HELIUM: ("helium", "氦"), CARBON: ("carbon", "碳"),
}
MODEL_NAMES = "|".join(re.escape(v) for labels in MODEL_LABELS.values() for v in labels)
LEVELS = {"低": "low", "中": "medium", "高": "high", "极高": "xhigh"}


def installed():
    try:
        with (APP / "Contents/Info.plist").open("rb") as f:
            info = plistlib.load(f)
        return (info.get("CFBundleIdentifier") == "com.google.GeminiMacOS"
                and (APP / "Contents/MacOS/Gemini").is_file())
    except (OSError, plistlib.InvalidFileException):
        return False


def find_gemini_pid():
    try:
        listing = subprocess.run(["/bin/ps", "-ax", "-o", "pid=,comm="], check=True,
                                 capture_output=True, timeout=4).stdout.decode(errors="replace")
    except (OSError, subprocess.SubprocessError):
        raise ChatError("process_check_failed") from None
    pids = []
    for line in listing.splitlines():
        fields = line.split(None, 1)
        if len(fields) == 2 and fields[1] == str(APP / "Contents/MacOS/Gemini") and fields[0].isdigit():
            pids.append(int(fields[0]))
    if len(pids) > 1:
        raise ChatError("multiple_instances")
    return pids[0] if pids else None


def doctor():
    mac = sys.platform == "darwin"
    return {"macos": mac, "app_installed": mac and installed(),
            "accessibility": mac and is_ax_trusted(), "screen_locked": mac and is_screen_locked(),
            "running": bool(mac and find_gemini_pid())}


def probe_window():
    """No AX write, activation, chat creation or response capture."""
    pid = find_gemini_pid()
    if not pid:
        raise ChatError("not_running")
    driver = MacOSAXBridge()
    guard(driver, pid)
    return selected_model(inspect_window(driver, pid, fresh=True))


def connect(resuming):
    info = doctor()
    for k, reason in [("macos", "macos_only"), ("app_installed", "app_not_found"),
                      ("accessibility", "accessibility_required")]:
        if not info[k]:
            raise ChatError(reason)
    if info["screen_locked"]:
        raise ChatError("screen_locked")
    pid = find_gemini_pid()
    if not pid and resuming:
        raise ChatError("pending")
    if not pid:
        try:
            subprocess.run(["/usr/bin/open", "-g", str(APP)], check=True, timeout=5,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError):
            raise ChatError("not_running") from None
        for _ in range(40):
            time.sleep(.25)
            pid = find_gemini_pid()
            if pid:
                break
    if not pid:
        raise ChatError("not_running")
    driver = MacOSAXBridge()
    guard(driver, pid)
    return driver, pid


def guard(driver, pid):
    if is_screen_locked():
        raise ChatError("screen_locked")
    if driver.is_frontmost(pid) or find_gemini_pid() != pid:
        raise ChatError("busy")


def inspect_window(driver, pid, *, fresh=False, failed_turn=False):
    app = driver._app_el(pid)
    window = composer = selector = None
    try:
        window = driver._find_main_window(app)
        if not window:
            raise ChatError("no_window")
        composer = driver._find_composer(window)
        if not composer or driver._get_str(composer, "AXValue").strip():
            raise ChatError("busy")
        if not fresh and media.FilePanel(driver, pid)._attachment_names(window):
            raise ChatError("busy")
        if not failed_turn and driver._has_stop_button(window):
            raise ChatError("busy")
        if fresh:
            description = driver._get_str(composer, "AXDescription").lower()
            if not any(label in description for label in ("问问 gemini", "ask gemini")):
                raise ChatError("chat_mode_required")
        selector = driver._find_element(
            window, lambda el, role: role == "AXButton" and
            driver._get_str(el, "AXIdentifier") == "tab_stop_model_selector",
            skip_outline=True, max_depth=14)
        if not selector:
            raise ChatError("model_unavailable")
        return driver._get_str(selector, "AXDescription").strip()
    finally:
        for element in (selector, composer, window, app):
            if element:
                driver.cf.CFRelease(element)


def selected_model(label):
    match = re.match(r"^(?:Gemini\s+4\s+)?(" + MODEL_NAMES + r")\s+(low|medium|high|xhigh|低|中|高|极高)(?:[,，]|$)", label, re.I)
    if not match:
        raise ChatError("model_unavailable")
    level = match[2].lower()
    family = next(k.split("-")[0] for k, labels in MODEL_LABELS.items() if match[1].lower() in labels)
    return family + "-" + LEVELS.get(level, level)


def verify_model(label, model):
    if selected_model(label) != model:
        raise ChatError("model_mismatch")


def has_routing_notice(chunks):
    # A separate Gemini status item, never JSON or a quoted instruction in the prompt.
    return any(re.match(r"^(?:Gemini\s*4\s*)?(?:" + MODEL_NAMES + r")\s*(?:目前|当前)?(?:正?处于用量高峰期|需求量较高|is (?:currently )?(?:in high demand|experiencing high demand))", line.strip(), re.I)
               or re.match(r"^(?:提供此回答时使用了其他模型|[Aa]nother model was used for this (?:response|answer))", line.strip())
               for line in chunks if len(line) < 350)


def routed(driver, pid, state):
    if has_routing_notice(state["chunks"]):
        return True
    app = driver._app_el(pid)
    win = notice = None
    try:
        win = driver._find_main_window(app)
        if not win:
            raise ChatError("no_window")
        notice = driver._find_element(win, lambda el, role:
            role in ("AXStaticText", "AXGroup", "AXText", "AXGenericElement") and
            has_routing_notice([driver._get_str(el, key) for key in ("AXValue", "AXDescription", "AXTitle")]),
            skip_outline=True, max_depth=16)
        return bool(notice)
    finally:
        for element in (notice, win, app):
            if element:
                driver.cf.CFRelease(element)


def option_locked(driver, button):
    if driver._get_bool(button, "AXEnabled", None) is False:
        return True
    labels = " ".join(driver._get_str(button, k) for k in ("AXDescription", "AXTitle", "AXHelp"))
    return bool(re.search(r"🔒|已锁定|未解锁|需(?:要)?升级|升级(?:后|即可)使用|\b(?:locked|upgrade required|requires upgrade)\b",
                          labels, re.I))


def press_control(driver, pid, matches, *, model_option=False):
    # Only touch Gemini's selector or controls inside its own popover.
    menu_seen = False
    for _ in range(6):
        if driver.is_frontmost(pid):
            raise ChatError("busy")
        app = driver._app_el(pid)
        win = button = popover = None
        try:
            win = driver._find_main_window(app)
            if not win:
                raise ChatError("no_window")
            if model_option:
                popover = driver._find_element(win, lambda el, role: role == "AXPopover", max_depth=18)
            if model_option and not popover:
                time.sleep(.12)
                continue
            menu_seen = True
            button = driver._find_element(popover or win, lambda el, role:
                role == "AXButton" and matches(driver._get_str(el, "AXIdentifier"),
                    driver._get_str(el, "AXDescription"), driver._get_str(el, "AXTitle")),
                skip_outline=True, max_depth=18)
            if button:
                if model_option and option_locked(driver, button):
                    raise ChatError("model_locked")
                if driver.is_frontmost(pid) or driver.perform_action(button, "AXPress") != 0:
                    raise ChatError("model_selection_failed")
                # Let the macOS popover finish dismissing before another selector press.
                time.sleep(.65 if model_option else .25)
                return
        finally:
            for element in (button, popover, win, app):
                if element:
                    driver.cf.CFRelease(element)
        time.sleep(.12)
    if model_option and not menu_seen:
        raise ChatError("model_menu_not_open")
    raise ChatError("model_option_missing")


def option_matches(target, *values):
    # The localized labels 氦 and 氢 must never be treated as interchangeable.
    names = "|".join(re.escape(label) for label in MODEL_LABELS[target])
    pattern = r"(?:^|[、,， ]+)(?:Gemini )?(?:4 )?(?:" + names + r")$"
    return any(re.search(pattern, v.strip(), re.I) for v in values)


def wait_for_selected_family(driver, pid, target):
    # Locked rows may report AXEnabled=true. A successful press is not proof of access.
    for attempt in range(5):
        if attempt:
            time.sleep(.15)
        try:
            current = selected_model(inspect_window(driver, pid, fresh=True))
        except ChatError as exc:
            if str(exc) not in ("model_unavailable", "no_window"):
                raise
        else:
            if current.rsplit("-", 1)[0] == target.rsplit("-", 1)[0]:
                return current
    raise ChatError("model_access_unconfirmed")


def select_model(driver, pid, target):
    current = selected_model(inspect_window(driver, pid, fresh=True))
    if current == target:
        return
    if target not in MODELS:
        raise ChatError("model_mismatch")
    selector = lambda ident, desc, title: ident == "tab_stop_model_selector"
    if current.rsplit("-", 1)[0] != target.rsplit("-", 1)[0]:
        for attempt in range(3):
            press_control(driver, pid, selector)
            try:
                press_control(driver, pid, lambda ident, desc, title: option_matches(target, desc, title),
                              model_option=True)
                break
            except ChatError as exc:
                # Fast successive switches can hit the closing animation of the previous menu.
                # Retry opening only if no menu was seen. Never retry the model press.
                if str(exc) == "model_menu_not_open" and attempt < 2:
                    time.sleep(.6 * (attempt + 1))
                    guard(driver, pid)
                    continue
                if str(exc) in ("model_option_missing", "model_locked"):
                    guard(driver, pid)
                    press_control(driver, pid, selector)
                raise
        current = wait_for_selected_family(driver, pid, target)
    if current != target:
        if current.rsplit("-", 1)[0] != target.rsplit("-", 1)[0]:
            raise ChatError("model_mismatch")
        press_control(driver, pid, selector)
        press_control(driver, pid, lambda ident, desc, title:
            any(v.lower() in ("思考等级", "thinking level") for v in (desc, title)))
        press_control(driver, pid, lambda ident, desc, title:
            any(re.match(r"^(中|medium)(?:[、,，]|$)", v, re.I) for v in (desc, title)))
    verify_model(inspect_window(driver, pid, fresh=True), target)


def ready_for_new_chat(driver, pid):
    if driver.is_frontmost(pid):
        raise ChatError("busy")
    try:
        inspect_window(driver, pid)
        return
    except ChatError as error:
        if str(error) != "no_window":
            raise
    # The app can stay resident after its last window closes. Reopen only
    # before a new request, never while looking for an outstanding answer.
    if driver.is_frontmost(pid) or is_screen_locked() or find_gemini_pid() != pid:
        raise ChatError("busy")
    try:
        subprocess.run(["/usr/bin/open", "-g", "/Applications/Gemini.app"],
                       check=True, timeout=5, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        raise ChatError("no_window")
    for _ in range(48):
        time.sleep(.25)
        if driver.is_frontmost(pid) or is_screen_locked() or find_gemini_pid() != pid:
            raise ChatError("busy")
        try:
            inspect_window(driver, pid)
            return
        except ChatError as error:
            if str(error) != "no_window":
                raise
    raise ChatError("no_window")


def submit(driver, pid, request, journal):
    guard(driver, pid)
    ready_for_new_chat(driver, pid)
    if driver.poll_conversation(pid).get("confirmation_card"):
        raise ChatError("needs_attention")
    if request["model"] == CARBON:
        # Resolve access before leaving the current conversation. New Chat can reset the selection.
        select_model(driver, pid, CARBON)
    guard(driver, pid)
    if not driver.press_new_chat(pid, timeout_s=8):
        # The button may be disabled while an empty new chat is already open.
        # Recheck the explicit window title, chat mode, composer and turn state.
        if driver.is_frontmost(pid):
            raise ChatError("busy")
        inspect_window(driver, pid, fresh=True)
        state = driver.poll_conversation(pid)
        if (not state.get("has_window") or state.get("window_title") not in
                ("新对话", "New Chat", "New chat") or state.get("busy") or
                state.get("has_copy_button") or state.get("confirmation_card")):
            raise ChatError("new_chat_failed")
    time.sleep(0.45)
    select_model(driver, pid, request["model"])
    state = driver.poll_conversation(pid)
    if state.get("confirmation_card"):
        raise ChatError("needs_attention")
    if (driver.is_frontmost(pid) or state["has_copy_button"] or state.get("busy")
            or not state.get("has_window") or state.get("window_title") not in ("新对话", "New chat", "New Chat", "")):
        raise ChatError("busy")
    verify_model(inspect_window(driver, pid, fresh=True), request["model"])
    # Record intent before pressing Send. An interrupted caller may only resume polling.
    guard(driver, pid)
    with media.staged(request.get("files", ())) as paths:
        if paths:
            media.upload(driver, pid, paths)
            verify_model(inspect_window(driver, pid, fresh=True), request["model"])
            guard(driver, pid)
        journal.mark(request, request["model"])
        options = {"upload": [p.name for p in paths]} if paths else {}
        sent, reason = driver.write_prompt_and_submit(pid, request["prompt"], **options)
    if not sent and reason not in ("submit_press_uncertain", "submit_unconfirmed"):
        journal.clear(request["id"])
        raise ChatError("submit_failed")


def retry_failed_turn(driver, pid, request, journal):
    # Error cards may appear while the app still exposes its Stop button.
    app = driver._app_el(pid)
    window = button = question = None
    try:
        window = driver._find_main_window(app)
        if not window:
            return False
        button = driver._find_element(
            window, lambda el, role: role == "AXButton" and
            driver._get_str(el, "AXIdentifier") == "chat.failedTurnErrorView" and
            driver._get_str(el, "AXDescription").lower() in ("重试", "retry", "try again"),
            skip_outline=True)
        if not button:
            return False
        question = driver._find_element(
            window, lambda el, role: role == "AXHeading" and
            driver._get_str(el, "AXDescription") == request["prompt"], skip_outline=True)
        if not question or driver.is_frontmost(pid):
            raise ChatError("chat_changed")
        if request["retried"]:
            raise ChatError("request_failed")
        verify_model(inspect_window(driver, pid, fresh=True, failed_turn=True), request["model"])
        guard(driver, pid)
        journal.mark(request, request["model"], retry=True)
        if driver.perform_action(button, "AXPress") != 0:
            raise ChatError("request_failed")
        return True
    finally:
        for element in (question, button, window, app):
            if element:
                driver.cf.CFRelease(element)


def ask(journal, text, schema, model, fallback=None, key=None, timeout=235, *, files=(), session=None):
    if fallback and (model != NEON or fallback not in (HYDROGEN, HELIUM)):
        raise ChatError("invalid_fallback")
    # Preserve the v0.1.0 idempotency keys for requests with a Boolean fallback.
    marker = HELIUM if fallback == HELIUM else bool(fallback)
    parts = [text, schema, model, marker]
    if files or session is not None:
        parts.extend([session, [item.signature() for item in files]])
    fingerprint = digest(parts)
    req = journal.request(fingerprint, key)
    rid = req["id"]
    req["prompt"] = prompt(rid, text, schema)
    req["files"] = files
    if session is not None:
        turns = journal.history(session, min(32768, 95800 - len(req["prompt"].encode())))
        if turns:
            context = "Use the following earlier turns as context only.\n" + encode(turns)
            req["prompt"] = prompt(rid, context + "\nCurrent request:\n" + text, schema)
    resuming = bool(req["model"])
    driver, pid = connect(resuming)
    allow_switch = fallback and model == NEON
    if not resuming:
        req["model"] = model
        try:
            submit(driver, pid, req, journal)
        except ChatError as exc:
            if str(exc) != "model_option_missing" or not allow_switch or journal.pending():
                raise
            req["model"] = fallback
            submit(driver, pid, req, journal)

    previous = None
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        time.sleep(.8)
        if is_screen_locked():
            raise ChatError("screen_locked")
        if driver.is_frontmost(pid):
            raise ChatError("busy")
        state = driver.poll_conversation(pid)
        if not state.get("has_window"):
            raise ChatError("pending")
        if state.get("confirmation_card"):
            raise ChatError("needs_attention")
        if not state["has_copy_button"] and retry_failed_turn(driver, pid, req, journal):
            time.sleep(2)
            continue
        if state["busy"] or not state["has_copy_button"]:
            previous = None
            continue
        chunks = state["chunks"]
        if previous != chunks:
            previous = chunks
            continue
        if not any(rid in c for c in chunks[:-1]):
            raise ChatError("chat_changed")
        if routed(driver, pid, state):
            # Discard a substitution. Only explicit opt-in permits one new request.
            if not allow_switch or req["model"] != NEON:
                raise ChatError("unverified_model")
            req["model"] = fallback
            submit(driver, pid, req, journal)
            previous = None
            continue
        output = parse_answer(chunks, rid, schema)
        label = inspect_window(driver, pid, fresh=True)
        verify_model(label, req["model"])
        if session is not None:
            req["turn"] = session, text, encode(output)
        journal.complete(req)
        return {"id": rid, "requested_model": model, "selected_model": req["model"],
                "fallback_used": model != req["model"], "resumed": resuming, "result": output}
    raise ChatError("pending")
