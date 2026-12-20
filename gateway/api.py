"""Small OpenAI Chat Completions adapter for the local desktop driver."""
import hmac
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import re
import secrets
import stat
import sys
import threading
import time
from urllib.parse import urlsplit

from . import __version__, desktop, media
from .core import ChatError, MODELS, TEXT, check_schema, decode, encode
from .state import ROOT, locked, private_directory


def token(root=ROOT):
    """Publish a complete random token atomically, even across concurrent first starts."""
    private_directory(root)
    path = root / "api-token"
    if not path.exists():
        tmp = root / (".token-" + secrets.token_hex(12))
        try:
            with open(os.open(tmp, os.O_WRONLY | os.O_EXCL | os.O_CREAT, 0o600), "wb") as f:
                f.write(secrets.token_hex(32).encode("ascii"))
            try:
                os.link(tmp, path)
            except FileExistsError:
                pass
        finally:
            tmp.unlink(missing_ok=True)
    with open(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        st = os.fstat(f.fileno())
        if (not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o077):
            raise ChatError("unsafe_token_file")
        key = f.read(65)
        if not re.fullmatch(b"[0-9a-f]{64}", key):
            raise ChatError("invalid_token_file")
        return key.decode("ascii")


def message_text(message, files=None):
    if not isinstance(message, dict) or set(message) != {"role", "content"}:
        raise ChatError("unsupported_message")
    role, value = message["role"], message["content"]
    if role not in ("system", "developer", "assistant", "user"):
        raise ChatError("unsupported_role")
    if isinstance(value, list):
        parts = []
        for part in value:
            if not isinstance(part, dict):
                raise ChatError("invalid_part")
            kind = part.get("type")
            if kind == "text" and set(part) == {"type", "text"} and isinstance(part["text"], str):
                parts.append(part["text"])
                continue
            if (files is None or role != "user" or kind not in ("image_url", "file")
                    or set(part) != {"type", kind} or not isinstance(part[kind], dict)):
                raise ChatError("unsupported_part")
            if len(files) >= media.COUNT:
                raise ChatError("too_many_files")
            data = part[kind]
            if kind == "image_url" and set(data) == {"url"}:
                files.append(media.inline(data["url"], image_only=True))
            elif kind == "file" and not set(data) - {"filename", "file_data"}:
                files.append(media.inline(data.get("file_data")))
            else:
                raise ChatError("invalid_attachment")
        value = "\n".join(parts)
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise ChatError("invalid_prompt")
    return {"role": role, "content": value}


def response_schema(fmt):
    if fmt is None or fmt == {"type": "text"}:
        return None
    if fmt == {"type": "json_object"}:
        return {"type": "object"}
    if (not isinstance(fmt, dict) or set(fmt) != {"type", "json_schema"}
            or fmt["type"] != "json_schema"):
        raise ChatError("invalid_response_format")
    spec = fmt["json_schema"]
    if (not isinstance(spec, dict) or not isinstance(spec.get("name"), str)
            or not re.fullmatch("[a-zA-Z0-9_-]{1,64}", spec["name"])
            or type(spec.get("strict", False)) is not bool
            or set(spec) - {"name", "schema", "strict", "description"}):
        raise ChatError("invalid_response_format")
    schema = spec.get("schema")
    check_schema(schema)
    return schema


def parse_chat(body):
    if not isinstance(body, dict):
        raise ChatError("invalid_request")
    if set(body) - {"model", "messages", "stream", "response_format", "n", "store"}:
        raise ChatError("unsupported_parameter")
    if body.get("model") not in MODELS:
        raise ChatError("model_not_found")
    if (type(body.get("stream", False)) is not bool or body.get("store", False) is not False
            or type(body.get("n", 1)) is not int or body.get("n", 1) != 1):
        raise ChatError("unsupported_parameter")
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages:
        raise ChatError("invalid_messages")
    files = []
    turns = [message_text(m) for m in messages[:-1]] + [message_text(messages[-1], files)]
    if turns[-1]["role"] != "user":
        raise ChatError("last_message_must_be_user")
    text = turns[0]["content"] if len(turns) == 1 else (
        "Use this ordered chat transcript as context. Follow the system and developer "
        "instructions, then respond to the final user message.\n" + encode(turns))
    return text, response_schema(body.get("response_format")), files


def model_info(name):
    return {"object": "model", "id": name, "created": 0, "owned_by": "gemini-desktop"}


def completion(receipt, structured):
    result = receipt["result"]
    content = encode(result) if structured else result["text"]
    return {"id": "chatcmpl-" + receipt["id"], "created": int(time.time()),
            "object": "chat.completion", "model": receipt["selected_model"],
            "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                         "finish_reason": "stop", "logprobs": None}]}


def events(answer):
    # Buffer until identity, model and schema checks all pass.
    choice = answer["choices"][0]
    header = {k: answer[k] for k in ("id", "created", "model")}
    for delta, finish in (({"role": "assistant"}, None),
                          ({"content": choice["message"]["content"]}, None), ({}, "stop")):
        yield {"object": "chat.completion.chunk", **header,
               "choices": [{"index": 0, "delta": delta, "finish_reason": finish}]}


def error_status(code):
    if code == "invalid_token":
        return 401
    if code in ("forbidden", "model_locked", "accessibility_required"):
        return 403
    if code in ("model_not_found", "not_found"):
        return 404
    if code in ("already_completed", "key_conflict", "other_request_pending", "pending", "busy",
                "chat_changed", "model_access_unconfirmed", "needs_attention", "screen_locked"):
        return 409
    if code in ("input_too_large", "reply_too_large"):
        return 413
    if code == "queue_timeout":
        return 429
    if code.startswith(("invalid_", "unsupported_")) and code != "invalid_reply":
        return 400
    if code in ("inline_data_required", "too_many_files", "last_message_must_be_user"):
        return 400
    return 502


class Gateway(ThreadingHTTPServer):
    daemon_threads = False
    request_queue_size = 12

    def __init__(self, port, key, *, root=ROOT, wait=60, timeout=235, runner=desktop.ask):
        self.key = key.encode("ascii")
        self.root, self.wait, self.timeout, self.runner = root, wait, timeout, runner
        self.slot = threading.Lock()
        self.capacity = threading.BoundedSemaphore(12)
        super().__init__(("127.0.0.1", port), Handler)

    def process_request(self, request, address):
        if not self.capacity.acquire(False):
            self.shutdown_request(request)
            return
        try:
            super().process_request(request, address)
        except BaseException:
            self.capacity.release()
            raise

    def process_request_thread(self, request, address):
        try:
            super().process_request_thread(request, address)
        finally:
            self.capacity.release()

    def ask(self, body, request_key):
        text, schema, files = parse_chat(body)
        start = time.monotonic()
        if not self.slot.acquire(timeout=self.wait):
            raise ChatError("queue_timeout")
        try:
            with locked(max(0, self.wait - (time.monotonic() - start)), self.root) as journal:
                result = self.runner(journal, text, schema or TEXT, body["model"], None,
                                     request_key, self.timeout, **({"files": files} if files else {}))
            return completion(result, schema is not None)
        finally:
            self.slot.release()


class Handler(BaseHTTPRequestHandler):
    timeout = 10
    server_version = "GeminiDesktopGateway/" + __version__
    sys_version = ""

    def log_message(self, *args):
        pass  # Never log headers, request paths or content.

    def output(self, obj, status=200, stream=False):
        if stream:
            data = "".join("data: " + encode(part) + "\n\n" for part in events(obj)) + "data: [DONE]\n\n"
        else:
            data = encode(obj)
        raw = data.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ("text/event-stream" if stream else "application/json") + "; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        if status >= 400:
            self.send_header("x-should-retry", "false")
        if status == 401:
            self.send_header("WWW-Authenticate", "Bearer")
        self.end_headers()
        self.wfile.write(raw)

    def authenticate(self):
        hosts = self.headers.get_all("Host", [])
        port = self.server.server_port
        if (len(hosts) != 1 or hosts[0] not in (f"127.0.0.1:{port}", f"localhost:{port}")
                or self.headers.get("Origin") is not None or self.headers.get("Sec-Fetch-Site") == "cross-site"):
            raise ChatError("forbidden")
        auth = self.headers.get_all("Authorization", [])
        if len(auth) != 1 or not hmac.compare_digest(auth[0].encode("latin-1"), b"Bearer " + self.server.key):
            raise ChatError("invalid_token")

    def dispatch(self):
        self.authenticate()
        path = urlsplit(self.path).path.rstrip("/")
        if self.command == "GET":
            if path == "/v1/models":
                return self.output({"object": "list", "data": [model_info(m) for m in MODELS]})
            name = path.removeprefix("/v1/models/")
            if path.startswith("/v1/models/") and name in MODELS:
                return self.output(model_info(name))
            raise ChatError("not_found")
        if path != "/v1/chat/completions":
            raise ChatError("not_found")
        sizes = self.headers.get_all("Content-Length", [])
        if (len(sizes) != 1 or not re.fullmatch(r"[0-9]{1,10}", sizes[0])
                or self.headers.get("Transfer-Encoding") is not None
                or self.headers.get_content_type() != "application/json"):
            raise ChatError("invalid_request")
        size = int(sizes[0])
        if size > 512 * 1024:
            # Let a client finishing a large write receive our 413 instead of a TCP reset.
            self.fail("input_too_large")
            self.connection.settimeout(.25)
            remaining = min(size, 4 * 1024 * 1024)
            deadline = time.monotonic() + .5
            while remaining > 0 and time.monotonic() < deadline:
                part = self.rfile.read1(min(remaining, 65536))
                if not part:
                    break
                remaining -= len(part)
            return
        keys = self.headers.get_all("Idempotency-Key", [])
        if len(keys) > 1 or (keys and not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", keys[0])):
            raise ChatError("invalid_key")
        raw = self.rfile.read(size)
        if len(raw) != size:
            raise ChatError("invalid_request")
        body = decode(raw.decode("utf-8"), "invalid_json")
        answer = self.server.ask(body, keys[0] if keys else None)
        self.output(answer, stream=body.get("stream", False))

    def do_GET(self):
        try:
            self.dispatch()
        except ChatError as exc:
            self.fail(str(exc))
        except (UnicodeError, ValueError):
            self.fail("invalid_request")
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        except Exception:
            self.fail("driver_error")

    do_POST = do_GET

    def fail(self, code):
        from .cli import HINTS
        status = error_status(code)
        kind = {401: "authentication_error", 403: "permission_error", 429: "rate_limit_error"}.get(
            status, "api_error" if status >= 500 else "invalid_request_error")
        self.output({"error": {"message": HINTS.get(code, code), "type": kind,
                               "param": None, "code": code}}, status)


def serve(port, wait, timeout):
    if not 1 <= port <= 65535:
        raise ChatError("invalid_port")
    try:
        server = Gateway(port, token(), wait=wait, timeout=timeout)
    except OSError as exc:
        raise ChatError("bind_failed") from exc
    with server:
        print(f"Gemini Desktop Gateway {__version__} at http://127.0.0.1:{port}/v1", file=sys.stderr, flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
    return 0
