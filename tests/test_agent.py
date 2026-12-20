import base64
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import Mock, patch

import build
from gateway import api, mcp, media
from gateway.core import ChatError, NEON
from gateway.state import locked


class Files(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.path = self.root / "note.txt"
        self.path.write_bytes(b"sample")

    def test_no_escape_or_special_files(self):
        (self.root / "link.txt").symlink_to(self.path)
        (self.root / "dir").symlink_to(self.root)
        os.mkfifo(self.root / "pipe.txt")
        for value in ("link.txt", "../note.txt", str(self.path), ".hidden.txt", "dir/note.txt", "pipe.txt"):
            with self.subTest(value=value), self.assertRaisesRegex(ChatError, "file_not_allowed"):
                media.snapshots([value], self.root)
        os.link(self.path, self.root / "hard.txt")
        with self.assertRaisesRegex(ChatError, "file_not_allowed"):
            media.snapshots(["hard.txt"], self.root)

    def test_immutable_and_private_stage(self):
        files = media.snapshots(["note.txt"], self.root)
        self.path.write_bytes(b"changed")
        self.assertNotEqual(files[0].signature(), media.snapshots(["note.txt"], self.root)[0].signature())
        with self.assertRaises(KeyboardInterrupt):
            with media.staged(files, self.root) as paths:
                path = paths[0]
                self.assertEqual(path.read_bytes(), b"sample")
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                raise KeyboardInterrupt
        self.assertFalse(path.exists())
        self.assertEqual(self.path.read_bytes(), b"changed")

    def test_limits(self):
        with patch.object(media, "LIMIT", 10), self.assertRaisesRegex(ChatError, "input_too_large"):
            media.snapshots(["note.txt"]*2, self.root)
        with self.assertRaisesRegex(ChatError, "too_many_files"):
            media.snapshots(["note.txt"]*5, self.root)
        for ext in (".png", ".jpg", ".webp", ".pdf", ".mov", ".mp4", ".bin"):
            with self.assertRaises(ChatError):
                media.checked(ext, b"fake")

    def test_mismatch_stops_before_next_file(self):
        panel = Mock()
        panel._current_attachments.side_effect = [[], ["other.txt"]]
        with patch.object(media, "FilePanel", return_value=panel), self.assertRaisesRegex(ChatError, "attachment_mismatch"):
            media.upload(None, 1, [self.path]*2)
        panel.attach_files.assert_called_once_with([self.path])

    def test_http_data_only(self):
        text = {"type": "text", "text": "read"}
        image = {"type": "image_url", "image_url": {"url": "data:image/png;base64," +
                 base64.b64encode(b"\x89PNG\r\n\x1a\nsample").decode()}}
        doc = {"type": "file", "file": {"file_data": "data:text/plain;base64,YWJj"}}
        body = {"model": NEON, "messages": [{"role": "user", "content": [text, image, doc]}]}
        question, schema, files = api.parse_chat(body)
        self.assertEqual((question, schema, files[1].data), ("read", None, b"abc"))
        for value in ("/etc/hosts", "https://example.org/file", "file:///local", "data:image/png;base64,xxx"):
            image["image_url"]["url"] = value
            with self.assertRaises(ChatError):
                api.parse_chat(body)
        body["messages"].append({"role": "user", "content": "again"})
        with self.assertRaisesRegex(ChatError, "unsupported_part"):
            api.parse_chat(body)

    def test_gateway_upgrade_and_reproducibility(self):
        dst = self.root / "test"
        build.build(dst)
        original = dst.read_bytes()
        build.build(dst, upgrade=True)
        self.assertEqual(original, dst.read_bytes())
        with self.assertRaises(SystemExit):
            build.build(self.path, upgrade=True)
        self.assertEqual(self.path.read_bytes(), b"sample")
        link = self.root / "symlink"
        link.symlink_to(dst)
        with self.assertRaises(SystemExit):
            build.build(link, upgrade=True)


class Protocol(unittest.TestCase):
    def setUp(self):
        self.server = mcp.Server()
        self.init = {"jsonrpc": "2.0", "id": 1, "method": "initialize",
                     "params": {"protocolVersion": "2025-06-18"}}

    def test_handshake_and_tools(self):
        discover = {"jsonrpc": "2.0", "id": "x", "method": "tools/list"}
        self.assertIn("error", self.server.dispatch(discover))
        self.assertEqual(self.server.dispatch(self.init)["result"]["protocolVersion"], "2025-06-18")
        self.assertIsNone(self.server.dispatch({"jsonrpc": "2.0", "method": "notifications/initialized"}))
        tools = self.server.dispatch(discover)["result"]["tools"]
        self.assertEqual(len(tools), 4)
        self.assertNotIn("files", tools[0]["inputSchema"]["properties"])
        self.assertIn("files", next(mcp.Server(Path.cwd()).tools())["inputSchema"]["properties"])

    def test_untrusted_arguments(self):
        self.server.dispatch(self.init)
        with patch.object(mcp.desktop, "ask") as ask:
            for options in ({"files": ["private.txt"]}, {"prompt": None}, {"key": "a b"}, {"session": []},
                            {"timeout": True}, {"model": "fake"}, {"schema": None}, {"fallback": "carbon-medium"}):
                reply = self.server.dispatch({"jsonrpc": "2.0", "method": "tools/call", "id": 2,
                    "params": {"name": "gemini_ask", "arguments": {"prompt": "hi", **options}}})
                self.assertTrue(reply["result"]["isError"])
            ask.assert_not_called()

    def test_stdio_protocol_only(self):
        with TemporaryDirectory() as tmp:
            cmd = Path(tmp) / "command"
            build.build(cmd)
            data = ["{", json.dumps(self.init), '{"jsonrpc":"2.0","method":"notifications/initialized"}',
                    '{"jsonrpc":"2.0","id":3,"method":"tools/call","params":{"name":"gemini_models"}}']
            reply = subprocess.run([sys.executable, "-I", str(cmd), "mcp"], input="\n".join(data)+"\n",
                                   text=True, capture_output=True, check=True, env={"HOME": tmp})
            self.assertEqual(reply.stderr, "")
            rows = [json.loads(line) for line in reply.stdout.splitlines()]
            self.assertEqual([row["id"] for row in rows], [None, 1, 3])
            self.assertEqual(rows[0]["error"]["code"], -32700)
            self.assertIn(NEON, rows[-1]["result"]["content"][0]["text"])


class Memory(unittest.TestCase):
    def test_isolation_limits_pending_and_forget(self):
        with TemporaryDirectory() as tmp, locked(0, Path(tmp)) as journal:
            for i in range(10):
                req = journal.request(str(i), None)
                req["turn"] = ("demo", str(i), "answer")
                journal.mark(req, NEON)
                journal.complete(req)
            self.assertEqual(journal.sessions(), [{"session": "demo", "turns": 8}])
            self.assertEqual(journal.history("demo")[0]["user"], "2")
            self.assertEqual(journal.history("demo", 5), [])
            self.assertEqual(journal.history("other"), [])
            pending = journal.request("final", None)
            journal.mark(pending, NEON)
            with self.assertRaisesRegex(ChatError, "other_request_pending"):
                journal.forget("demo")
            journal.clear(pending["id"])
            self.assertEqual(journal.forget("demo"), 8)
            self.assertEqual(journal.sessions(), [])
