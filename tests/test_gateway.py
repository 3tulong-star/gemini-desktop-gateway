import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from contextlib import ExitStack, redirect_stdout, redirect_stderr
from unittest.mock import patch, Mock

from gateway import desktop, cli
from gateway.core import NEON, HYDROGEN, CARBON, TEXT, ChatError, check_schema, matches, parse_answer
from gateway.state import locked


original_select = desktop.select_model


class Contract(unittest.TestCase):
    def test_languages(self):
        self.assertEqual(desktop.selected_model("Gemini 4 Neon 中，模型"), NEON)
        self.assertEqual(desktop.selected_model("Hydrogen medium, model"), HYDROGEN)
        self.assertTrue(desktop.has_routing_notice(["Neon目前处于用量高峰期"]))
        self.assertTrue(desktop.has_routing_notice(["Another model was used for this response"]))
        self.assertFalse(desktop.has_routing_notice(['{"text":"Neon目前处于用量高峰期"}']))

    def test_schema(self):
        schema = json.loads(Path("examples/summary.json").read_text())
        check_schema(schema)
        self.assertTrue(matches({"summary": "a", "keywords": ["b"]}, schema))
        self.assertFalse(matches({"summary": "a", "keywords": [False]}, schema))
        self.assertFalse(matches({"summary": "a", "keywords": [], "extra": 1}, schema))
        self.assertFalse(matches(True, {"type": "integer"}))
        with self.assertRaisesRegex(ChatError, "unsupported"):
            check_schema({"type": "object", "oneOf": []})

    def test_rejects_wrong_or_ambiguous_reply(self):
        for raw in ['{"request_id":"old","result":{"text":"x"}}',
                    '{"request_id":"id","result":{"text":"x","text":"y"}}',
                    '{"request_id":"id","result":{"text":3}}',
                    '{"request_id":"id","result":{"text":NaN}}']:
            with self.assertRaises(ChatError):
                parse_answer(["id", raw], "id", TEXT)
        with self.assertRaisesRegex(ChatError, "chat_changed"):
            parse_answer(["another chat", "id"], "id", TEXT)

    def test_closed_app_with_pending_request_does_not_launch(self):
        with patch.object(desktop, "doctor", return_value=dict(macos=True, app_installed=True,
                  accessibility=True, screen_locked=False)), patch.object(desktop, "find_gemini_pid", return_value=None), \
                patch.object(desktop.subprocess, "run") as run:
            with self.assertRaisesRegex(ChatError, "pending"):
                desktop.connect(True)
            run.assert_not_called()

    def test_queue(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cmd = """from gateway.state import locked
from gateway.core import ChatError
from pathlib import Path
import sys
try:
    with locked(0,Path(sys.argv[1])): print('ok')
except ChatError as exc: print(exc)"""
            def probe():
                return subprocess.check_output([sys.executable, "-B", "-c", cmd, tmp], text=True).strip()
            with locked(0, root):
                self.assertEqual(probe(), "queue_timeout")
            self.assertEqual(probe(), "ok")


class DesktopFlow(unittest.TestCase):
    """Real CLI, journal, model checks and polling with an offline desktop double."""

    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.driver = Mock()
        self.driver.is_frontmost.return_value = False
        self.driver._find_main_window.return_value = None
        self.driver.press_new_chat.return_value = True
        self.driver.press_new_chat.side_effect = self.reset
        self.driver.poll_conversation.side_effect = self.poll
        self.driver.write_prompt_and_submit.side_effect = self.send
        self.requests = []
        self.selected = NEON
        self.wrong_label = self.substitution = self.interrupt = self.confirm = False
        self.reset()
        for obj, attr, value in [
            (cli, "locked", lambda wait: locked(wait, self.root)),
            (desktop, "connect", lambda resume: (self.driver, 42)),
            (desktop, "find_gemini_pid", lambda: 42),
            (desktop, "is_screen_locked", lambda: False),
            (desktop, "inspect_window", self.selector),
            (desktop, "select_model", self.select),
            (desktop, "routed", lambda driver, pid, state: self.substitution and self.selected == NEON),
            (desktop.time, "sleep", lambda seconds: None)
        ]:
            stack.enter_context(patch.object(obj, attr, value))

    def reset(self, *args, **kwargs):
        self.chunks = []
        return True

    def poll(self, pid):
        return dict(has_window=True, has_copy_button=bool(self.chunks), busy=False,
                    confirmation_card=self.confirm, chunks=list(self.chunks), window_title="New Chat")

    def selector(self, *args, **kwargs):
        return "Neon 高" if self.wrong_label else self.selected.replace("-", " ")

    def select(self, driver, pid, target):
        self.selected = target

    def send(self, pid, msg):
        rid = json.loads(msg.splitlines()[1])["properties"]["request_id"]["enum"][0]
        self.requests.append(self.selected)
        self.chunks = [msg, json.dumps({"request_id": rid, "result": {"text": "fixture answer"}})]
        if self.interrupt:
            raise KeyboardInterrupt
        return True, "submitted"

    def call(self, *args, ok=True):
        out, err = io.StringIO(), io.StringIO()
        with patch.object(sys, "argv", ["gemini-gateway", *args]), redirect_stdout(out), redirect_stderr(err):
            code = cli.main()
        self.assertEqual(code == 0, ok, (code, out.getvalue(), err.getvalue()))
        return json.loads(out.getvalue() if ok else err.getvalue())

    def test_key_dedup_and_no_plaintext_state(self):
        args = ["ask", "--json", "--key", "my-private-key", "private request"]
        result = self.call(*args)
        self.assertEqual(result["result"], {"text": "fixture answer"})
        self.assertIsNone(self.call("status")["pending"])
        self.assertEqual(self.call(*args, ok=False)["error"], "already_completed")
        self.assertEqual(self.call(*args[:-1], "changed", ok=False)["error"], "key_conflict")
        self.assertEqual(self.requests, [NEON])
        data = (self.root/"state.sqlite").read_bytes()
        for word in (b"private request", b"fixture answer", b"my-private-key"):
            self.assertNotIn(word, data)

    def test_interrupted_resume_without_resending(self):
        self.interrupt = True
        args = ["ask", "--json", "read me"]
        self.assertEqual(self.call(*args, ok=False)["error"], "interrupted")
        pending = self.call("status")["pending"]
        self.assertEqual(self.call("ask", "different", ok=False)["error"], "other_request_pending")
        self.assertEqual(self.call("abandon", "wrong", ok=False)["error"], "pending_id_mismatch")
        res = self.call(*args)
        self.assertEqual(res["id"], pending["id"])
        self.assertTrue(res["resumed"])
        self.assertEqual(self.requests, [NEON])

    def test_default_rejects_silent_switch(self):
        self.substitution = True
        self.assertEqual(self.call("ask", "test", ok=False)["error"], "unverified_model")
        self.assertEqual(self.requests, [NEON])
        rid = self.call("status")["pending"]["id"]
        self.assertIsNone(self.call("abandon", rid)["pending"])

    def test_explicit_fallback(self):
        self.substitution = True
        r = self.call("ask", "--json", "--fallback", HYDROGEN, "test")
        self.assertEqual(self.requests, [NEON, HYDROGEN])
        self.assertTrue(r["fallback_used"])
        self.assertEqual(r["selected_model"], HYDROGEN)

    def test_missing_model_or_wrong_level(self):
        self.wrong_label = True
        self.assertEqual(self.call("ask", "test", ok=False)["error"], "model_mismatch")

    def test_confirmation_is_not_pressed(self):
        self.confirm = True
        self.assertEqual(self.call("ask", "test", ok=False)["error"], "needs_attention")
        self.assertFalse(self.requests)
        self.driver.press_new_chat.assert_not_called()

    def test_locked_and_foreground(self):
        self.driver.is_frontmost.return_value = True
        self.assertEqual(self.call("ask", "test", ok=False)["error"], "busy")
        with patch.object(desktop, "is_screen_locked", return_value=True):
            self.assertEqual(self.call("ask", "test", ok=False)["error"], "screen_locked")
        self.assertFalse(self.requests)

    def test_switch_menu_zh(self):
        controls = []
        with patch.object(desktop, "press_control", lambda driver, pid, match, **kw: controls.append(match)), \
                patch.object(desktop, "inspect_window", side_effect=["Neon 高", "Hydrogen 高", "Hydrogen 中"]):
            original_select(self.driver, 42, HYDROGEN)
        self.assertEqual(len(controls), 5)
        self.assertTrue(controls[1]("", "日常帮助、4 Hydrogen", ""))
        self.assertTrue(controls[3]("", "思考等级", ""))
        self.assertTrue(controls[4]("", "中、深度适中", ""))
        self.assertFalse(controls[4]("", "高、超级详尽", ""))

    def test_unconfirmed_submit_stays_pending(self):
        def uncertain(pid, msg):
            self.send(pid, msg)
            return False, "submit_unconfirmed"
        self.driver.write_prompt_and_submit.side_effect = uncertain
        self.assertEqual(self.call("ask", "--json", "once")["result"]["text"], "fixture answer")
        self.assertEqual(self.requests, [NEON])

    def test_window_loss_does_not_trigger_another_chat(self):
        self.interrupt = True
        self.call("ask", "test", ok=False)
        self.driver.poll_conversation.side_effect = lambda pid: {"has_window": False}
        self.assertEqual(self.call("ask", "test", ok=False)["error"], "pending")
        self.assertEqual(self.requests, [NEON])

    def test_model_switch_needs_explicit_permission(self):
        def unavailable(driver, pid, target):
            if target == NEON:
                raise ChatError("model_option_missing")
            self.selected = target
        with patch.object(desktop, "select_model", unavailable):
            self.assertEqual(self.call("ask", "test", ok=False)["error"], "model_option_missing")
            self.assertIsNone(self.call("status")["pending"])
            r = self.call("ask", "--json", "--fallback", HYDROGEN, "test")
            self.assertTrue(r["fallback_used"])
        self.assertEqual(self.requests, [HYDROGEN])

    def test_helium_is_separate_from_hydrogen(self):
        from gateway.core import HELIUM
        for label in ("氦 中，选择模型", "Helium medium, model", "Gemini 4 Helium 中"):
            self.assertEqual(desktop.selected_model(label), HELIUM)
            with self.assertRaisesRegex(ChatError, "model_mismatch"):
                desktop.verify_model(label, HYDROGEN)
        for label in ("日常帮助、新、氦", "Everyday help, New, Helium"):
            self.assertTrue(desktop.option_matches(HELIUM, label))
            self.assertFalse(desktop.option_matches(HYDROGEN, label))
        self.assertFalse(desktop.option_matches(HELIUM, "Hydrogen"))
        self.assertTrue(desktop.has_routing_notice(["氦目前处于用量高峰期"]))

    def test_explicit_helium_fallback(self):
        from gateway.core import HELIUM
        self.substitution = True
        r = self.call("ask", "--json", "--fallback", HELIUM, "test")
        self.assertTrue(r["fallback_used"])
        self.assertEqual(r["selected_model"], HELIUM)
        self.assertEqual(self.requests, [NEON, HELIUM])

    def test_helium_resume_and_dedup(self):
        from gateway.core import HELIUM
        self.interrupt = True
        args = ["ask", "--json", "--model", HELIUM, "--key", "task001", "test"]
        self.assertEqual(self.call(*args, ok=False)["error"], "interrupted")
        resumed = self.call(*args)
        self.assertTrue(resumed["resumed"])
        self.assertEqual(resumed["selected_model"], HELIUM)
        self.assertEqual(self.call(*args, ok=False)["error"], "already_completed")
        self.assertEqual(self.requests, [HELIUM])

    def test_mismatched_fallback_fails_before_sending(self):
        self.assertEqual(self.call("ask", "--model", "helium-medium", "--fallback", HYDROGEN,
                                   "test", ok=False)["error"], "invalid_fallback")
        self.assertFalse(self.requests)

    def test_carbon_localization(self):
        for label in ("Carbon 中，选择模型", "Gemini 4 Carbon medium, select model", "碳 中"):
            self.assertEqual(desktop.selected_model(label), CARBON)
        self.assertTrue(desktop.option_matches(CARBON, "代码和复杂工作、Carbon"))
        self.assertFalse(desktop.option_matches(CARBON, "Carbon Pro"))
        self.assertTrue(desktop.has_routing_notice(["Carbon is currently in high demand"]))
        self.assertTrue(desktop.has_routing_notice(["Carbon目前处于用量高峰期"]))

    def test_carbon_enabled_account(self):
        res = self.call("ask", "--model", CARBON, "--json", "example")
        self.assertEqual(res["selected_model"], CARBON)
        self.assertEqual(res["requested_model"], CARBON)
        self.assertFalse(res["fallback_used"])
        self.assertEqual(self.requests, [CARBON])

    def test_carbon_disabled_option_is_never_pressed(self):
        self.driver._find_main_window.return_value = "window"
        self.driver._find_element.side_effect = ["menu", "button"]
        self.driver._get_bool.return_value = False
        with self.assertRaisesRegex(ChatError, "model_locked"):
            desktop.press_control(self.driver, 42, lambda *a: True, model_option=True)
        self.driver.perform_action.assert_not_called()

    def test_carbon_lock_in_help_text(self):
        self.driver._get_bool.return_value = True
        self.driver._get_str.side_effect = lambda button,k: "需升级" if k == "AXHelp" else ""
        self.assertTrue(desktop.option_locked(self.driver, "button"))

    def test_carbon_clickable_but_selector_stays_neon(self):
        with patch.object(desktop, "select_model", original_select), patch.object(desktop, "press_control") as press:
            result = self.call("ask", "--model", CARBON, "test", ok=False)
            self.assertEqual(press.call_count, 2)
        self.assertEqual(result["error"], "model_access_unconfirmed")
        self.driver.press_new_chat.assert_not_called()
        self.driver.write_prompt_and_submit.assert_not_called()
        self.assertIsNone(self.call("status")["pending"])

    def test_carbon_switch_requires_verified_level(self):
        with patch.object(desktop, "press_control") as press, patch.object(
                desktop, "inspect_window", side_effect=["Neon 中", "Neon 中", "Carbon 高", "Carbon 高"]):
            with self.assertRaisesRegex(ChatError, "model_mismatch"):
                original_select(self.driver, 42, CARBON)
            self.assertEqual(press.call_count, 5)

    def test_selector_resets_before_submit(self):
        with patch.object(desktop, "inspect_window", return_value="Neon 中"):
            result = self.call("ask", "--model", CARBON, "test", ok=False)
        self.assertEqual(result["error"], "model_mismatch")
        self.assertFalse(self.requests)
        self.assertIsNone(self.call("status")["pending"])

    def test_transient_menu_does_not_repeat_selection(self):
        with patch.object(desktop, "press_control", side_effect=[
                None, ChatError("model_menu_not_open"), None, None]) as press, patch.object(
                desktop, "inspect_window", side_effect=["Neon 中", "Carbon 中", "Carbon 中"]):
            original_select(self.driver, 42, CARBON)
            self.assertEqual(press.call_count, 4)

    def test_carbon_no_fallback(self):
        resp = self.call("ask", "--model", CARBON, "--fallback", "helium-medium", "test", ok=False)
        self.assertEqual(resp["error"], "invalid_fallback")
        self.assertFalse(self.requests)

    def test_model_menu_retries_are_bounded(self):
        with patch.object(desktop, "press_control", side_effect=[
                None, ChatError("model_menu_not_open")] * 3) as press:
            with self.assertRaisesRegex(ChatError, "model_menu_not_open"):
                original_select(self.driver, 42, CARBON)
            self.assertEqual(press.call_count, 6)
            self.assertFalse(self.requests)

    def test_session_replay_and_forget(self):
        self.call("ask", "--json", "--session", "demo", "test-memory-123")
        self.call("ask", "--json", "--session", "other", "unrelated")
        self.assertNotIn("test-memory-123", self.driver.write_prompt_and_submit.call_args.args[1])
        self.call("ask", "--json", "--session", "demo", "next")
        self.assertIn("test-memory-123", self.driver.write_prompt_and_submit.call_args.args[1])
        self.assertNotIn("unrelated", self.driver.write_prompt_and_submit.call_args.args[1])
        self.assertEqual(self.call("forget", "demo")["removed"], 2)
        self.assertEqual(self.call("sessions")["sessions"], [{"session": "other", "turns": 1}])

    def test_session_interruption_commits_exactly_one_turn(self):
        self.interrupt = True
        args = ["ask", "--session", "qa", "--key", "repeat", "--json", "fixture"]
        self.assertEqual(self.call(*args, ok=False)["error"], "interrupted")
        self.assertEqual(self.call("sessions")["sessions"], [])
        self.assertTrue(self.call(*args)["resumed"])
        self.assertEqual(self.call("sessions")["sessions"], [{"session": "qa", "turns": 1}])
        self.assertEqual(self.requests, [NEON])
        self.assertEqual(self.call(*args, ok=False)["error"], "already_completed")

    def test_file_bytes_part_of_key(self):
        source = self.root / "test.txt"
        source.write_text("one")
        args = ["ask", "--json", "--key", "photo", "--file", str(source), "read"]
        from gateway import media
        stage = media.staged
        self.driver.write_prompt_and_submit.side_effect = lambda pid, msg, upload: self.send(pid, msg)
        with patch.object(media, "staged", lambda files: stage(files, self.root)), patch.object(media, "upload") as upload:
            self.call(*args)
            upload.assert_called_once()
            source.write_text("two")
            self.assertEqual(self.call(*args, ok=False)["error"], "key_conflict")
            self.assertEqual(self.requests, [NEON])
            self.assertFalse(list(self.root.glob("gdg-*")))
