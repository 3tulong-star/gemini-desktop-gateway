import http.client
import json
from pathlib import Path
import stat
import tempfile
import threading
import unittest
from unittest.mock import Mock

from gateway import api
from gateway.core import ChatError, MODELS, NEON, CARBON, TEXT


class HttpTest(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.key = api.token(self.root)
        self.runner = Mock(return_value={"selected_model": NEON, "result": {"text": "好的"}, "id": "123"})
        self.srv = api.Gateway(0, self.key, root=self.root, runner=self.runner, wait=0)
        self.thread = threading.Thread(target=self.srv.serve_forever, args=(.01,), daemon=True)
        self.thread.start()
        self.addCleanup(self.close)
        self.body = {"model": NEON, "messages": [{"role": "user", "content": "test"}]}

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()
        self.thread.join(3)
        self.assertFalse(self.thread.is_alive())

    def request(self, path="/v1/chat/completions", method="POST", body=None, headers=None):
        conn = http.client.HTTPConnection(*self.srv.server_address, timeout=3)
        try:
            h = {"Authorization": "Bearer "+self.key, "Content-Type": "application/json"}
            h.update(headers or {})
            raw = None if method == "GET" else (body if isinstance(body, bytes)
                                               else json.dumps(self.body if body is None else body))
            conn.request(method, path, body=raw, headers=h)
            r = conn.getresponse()
            value = r.read().decode("utf-8")
            self.assertFalse(self.key in value)
            if r.status >= 400:
                self.assertEqual(r.headers.get("x-should-retry"), "false")
            return r.status, value if "event-stream" in r.headers["Content-Type"] else json.loads(value)
        finally:
            conn.close()

    def test_token_private_persistent_and_not_following_symlinks(self):
        self.assertTrue(api.token(self.root) == self.key)
        token = self.root/"api-token"
        self.assertEqual(stat.S_IMODE(token.stat().st_mode), 0o600)
        token.chmod(0o644)
        with self.assertRaisesRegex(ChatError, "unsafe_token_file"):
            api.token(self.root)
        token.rename(self.root/"orig")
        token.symlink_to(self.root/"orig")
        with self.assertRaises(OSError):
            api.token(self.root)

    def test_auth_and_loopback(self):
        self.assertEqual(self.srv.server_address[0], "127.0.0.1")
        for h, status in [({"Authorization": "Bearer bad"}, 401),
                          ({"Authorization": ""}, 401), ({"Host": "example.org"}, 403),
                          ({"Origin": "https://example.org"}, 403)]:
            self.assertEqual(self.request(headers=h)[0], status)
        self.runner.assert_not_called()

    def test_models(self):
        code, data = self.request("/v1/models", "GET")
        self.assertEqual(code, 200)
        self.assertEqual([m["id"] for m in data["data"]], list(MODELS))
        self.assertEqual(self.request("/v1/models/"+CARBON, "GET")[1]["id"], CARBON)
        self.assertEqual(self.request("/v1/models/missing", "GET")[0], 404)
        self.runner.assert_not_called()

    def test_chat(self):
        code, data = self.request(headers={"Idempotency-Key": "demo-01"})
        self.assertEqual(code, 200)
        self.assertEqual(data["choices"][0]["message"], {"role": "assistant", "content": "好的"})
        self.assertEqual(data["model"], NEON)
        self.assertEqual(data["object"], "chat.completion")
        self.assertNotIn("usage", data)
        self.assertEqual(self.runner.call_args.args[1:], ("test", TEXT, NEON, None, "demo-01", 235))

    def test_transcript(self):
        self.body["messages"] = [{"role": "system", "content": "Keep it short"},
                                 {"role": "user", "content": "Start"},
                                 {"role": "assistant", "content": "OK"},
                                 {"role": "user", "content": [{"type": "text", "text": "Go"}]}]
        self.assertEqual(self.request()[0], 200)
        transcript = json.loads(self.runner.call_args.args[1].split("\n", 1)[1])
        self.assertEqual(transcript[-1]["content"], "Go")
        self.assertEqual(transcript[0]["role"], "system")

    def test_structured_stream(self):
        self.runner.return_value["result"] = {"count": 12}
        shape = {"type": "object", "properties": {"count": {"type": "integer"}}, "required": ["count"]}
        self.body.update(stream=True, response_format={"type": "json_schema",
            "json_schema": {"name": "count", "schema": shape, "strict": True}})
        code, raw = self.request()
        self.assertEqual(code, 200)
        rows = [line[6:] for line in raw.splitlines() if line]
        self.assertEqual(rows.pop(), "[DONE]")
        frames = [json.loads(line)["choices"][0] for line in rows]
        self.assertEqual(frames[0]["delta"]["role"], "assistant")
        self.assertEqual(json.loads(frames[1]["delta"]["content"]), {"count": 12})
        self.assertEqual(frames[2]["finish_reason"], "stop")
        self.assertEqual(self.runner.call_args.args[2], shape)

    def test_json_object(self):
        self.body.update(response_format={"type": "json_object"})
        self.assertEqual(self.request()[0], 200)
        self.assertEqual(self.runner.call_args.args[2], {"type": "object"})

    def test_bad_inputs_do_not_reach_desktop(self):
        for patch in [{"tools": []}, {"n": 2}, {"stream": "true"}, {"store": True},
                      {"messages": []}, {"messages": [{"role": "user", "content": [{"type": "image_url"}]}]},
                      {"response_format": {"type": "json_schema", "json_schema": {"name": "x",
                        "schema": {"type": "object", "oneOf": []}}}}]:
            self.assertEqual(self.request(body={**self.body, **patch})[0], 400)
        self.assertEqual(self.request(body={**self.body, "model": "auto"})[0], 404)
        self.assertEqual(self.request(body=b'{"a":1,"a":2}')[0], 400)
        self.assertEqual(self.request(body=b'X'*524289)[0], 413)
        self.assertEqual(self.request(headers={"Idempotency-Key": "wrong key"})[0], 400)
        self.runner.assert_not_called()

    def test_concurrent_request(self):
        with self.srv.slot:
            self.assertEqual(self.request()[0], 429)
        self.runner.assert_not_called()

    def test_desktop_errors_are_not_successful_streams(self):
        self.body.update(stream=True)
        for err, expected in [("already_completed", 409), ("pending", 409),
                              ("model_access_unconfirmed", 409), ("model_locked", 403),
                              ("invalid_reply", 502), ("schema_mismatch", 502), ("queue_timeout", 429)]:
            self.runner.side_effect = ChatError(err)
            code, reply = self.request()
            self.assertEqual(code, expected)
            self.assertEqual(reply["error"]["code"], err)

    def test_private_internal_error(self):
        self.runner.side_effect = RuntimeError("private information")
        code, reply = self.request()
        self.assertEqual(code, 502)
        self.assertNotIn("private information", str(reply))
