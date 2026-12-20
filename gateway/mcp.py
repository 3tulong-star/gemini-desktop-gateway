"""Synchronous MCP tools over newline-delimited JSON-RPC. One Gemini window."""
import re
import sqlite3
import sys

from . import __version__, desktop, media
from .core import ChatError, MODELS, NEON, HYDROGEN, HELIUM, TEXT, check_schema, decode, encode
from .state import locked, session_name

VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
MAX_LINE = 512 * 1024
ASK = {
    "prompt": {"type": "string", "minLength": 1, "maxLength": 96000},
    "model": {"type": "string", "enum": list(MODELS), "default": NEON},
    "fallback": {"type": "string", "enum": [HYDROGEN, HELIUM],
                 "description": "Optional alternate for Neon. Requires user consent."},
    "key": {"type": "string", "pattern": "^[A-Za-z0-9._:-]{1,128}$",
            "description": "Keep this job key and input unchanged on recovery."},
    "session": {"type": "string", "pattern": "^[A-Za-z0-9._:-]{1,64}$",
                "description": "Opt into local plaintext history and replay of recent text turns."},
    "schema": {"type": "object", "description": "Optional JSON object schema for result."},
    "timeout": {"type": "integer", "minimum": 1, "maximum": 1800, "default": 235},
}
FILES = {"type": "array", "items": {"type": "string"}, "maxItems": media.COUNT,
         "description": "Relative to the configured input directory. Only attach authorized files."}
DESCRIPTIONS = {
    "gemini_ask": "Send a prompt to the signed-in Gemini desktop app. Returns a receipt and result.",
    "gemini_status": "Check local prerequisites and pending request metadata without sending.",
    "gemini_models": "List recognized model labels. Account access is checked on use.",
    "gemini_sessions": "List local session names and retained turn counts, without messages."
}


class Server:
    def __init__(self, directory=None):
        self.directory = directory
        self.initialized = False
        self.properties = dict(ASK)
        if directory is not None:
            self.properties["files"] = FILES

    def tools(self):
        for name, description in DESCRIPTIONS.items():
            ask = name == "gemini_ask"
            yield {"name": name, "description": description,
                   "inputSchema": {"type": "object", "additionalProperties": False,
                                   "properties": self.properties if ask else {},
                                   "required": ["prompt"] if ask else []},
                   "annotations": {"readOnlyHint": not ask, "openWorldHint": ask,
                                   "destructiveHint": False, "idempotentHint": not ask}}

    def call(self, name, args):
        if name != "gemini_ask":
            if args:
                raise ChatError("invalid_arguments")
            if name == "gemini_models":
                return {"models": list(MODELS), "default": NEON}
            with locked(0) as journal:
                if name == "gemini_sessions":
                    return {"sessions": journal.sessions()}
                row = journal.pending()
                return {"version": __version__, **desktop.doctor(),
                        "pending": {k: row[k] for k in ("id", "model", "started", "retried")} if row else None}
        if set(args) - self.properties.keys():
            raise ChatError("invalid_arguments")
        text, model = args.get("prompt"), args.get("model", NEON)
        if not isinstance(text, str) or not text.strip() or "\0" in text or len(text.encode()) > 96000:
            raise ChatError("invalid_prompt")
        if model not in MODELS:
            raise ChatError("model_not_found")
        if "fallback" in args and (model != NEON or args["fallback"] not in (HELIUM, HYDROGEN)):
            raise ChatError("invalid_fallback")
        key = args.get("key")
        if "key" in args and (not isinstance(key, str) or not re.fullmatch(ASK["key"]["pattern"], key)):
            raise ChatError("invalid_key")
        if "session" in args:
            session_name(args["session"])
        timeout = args.get("timeout", 235)
        if type(timeout) is not int or not 1 <= timeout <= 1800:
            raise ChatError("invalid_timeout")
        paths, schema = args.get("files", []), args.get("schema", TEXT)
        if not isinstance(paths, list):
            raise ChatError("invalid_attachment")
        if len(encode(schema).encode()) > 48000:
            raise ChatError("schema_too_large")
        check_schema(schema)
        with locked(60) as journal:
            return desktop.ask(journal, text, schema, model, args.get("fallback"), key, timeout,
                               files=media.snapshots(paths, self.directory), session=args.get("session"))

    def dispatch(self, msg):
        if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0" or not isinstance(msg.get("method"), str):
            return failure(None, -32600, "Invalid request")
        method, args = msg["method"], msg.get("params", {})
        if "id" not in msg:
            return None
        rid = msg["id"]
        if type(rid) not in (int, str):
            return failure(None, -32600, "Invalid request ID")
        if not isinstance(args, dict):
            return failure(rid, -32602, "Invalid params")
        if method == "initialize":
            version = args.get("protocolVersion")
            if not isinstance(version, str):
                return failure(rid, -32602, "Missing protocolVersion")
            self.initialized = True
            result = {"protocolVersion": version if version in VERSIONS else VERSIONS[0],
                      "capabilities": {"tools": {"listChanged": False}},
                      "serverInfo": {"name": "gemini-desktop-gateway", "version": __version__}}
        elif method == "ping":
            result = {}
        elif not self.initialized:
            return failure(rid, -32002, "Initialize first")
        elif method == "tools/list":
            result = {"tools": list(self.tools())}
        elif method == "tools/call":
            name, params = args.get("name"), args.get("arguments", {})
            if not isinstance(name, str) or name not in DESCRIPTIONS or not isinstance(params, dict):
                return failure(rid, -32602, "Invalid tool or arguments")
            try:
                data = self.call(name, params)
            except ChatError as err:
                data = {"error": str(err)}
            except (OSError, sqlite3.Error):
                data = {"error": "local_io_error"}
            except Exception:
                data = {"error": "driver_error"}
            result = {"isError": "error" in data, "content": [{"type": "text", "text": encode(data)}]}
        else:
            return failure(rid, -32601, "Method not found")
        return {"jsonrpc": "2.0", "id": rid, "result": result}


def failure(rid, code, message):
    return {"jsonrpc": "2.0", "id": rid, "error": {"code": code, "message": message}}


def serve_stdio(directory):
    if directory is not None:
        if directory.is_symlink() or not directory.is_dir():
            raise ChatError("invalid_directory")
        directory = directory.resolve(strict=True)
        if directory in (directory.parent, directory.home()):
            raise ChatError("invalid_directory")
    server = Server(directory)
    source = sys.stdin.buffer
    while True:
        raw = source.readline(MAX_LINE + 1)
        if not raw:
            return 0
        if len(raw) > MAX_LINE:
            while raw and not raw.endswith(b"\n"):
                raw = source.readline(MAX_LINE + 1)
            reply = failure(None, -32600, "Input too large")
        else:
            try:
                reply = server.dispatch(decode(raw.decode("utf-8"), "invalid_json"))
            except (ChatError, UnicodeError):
                reply = failure(None, -32700, "Parse error")
        if reply is not None:
            sys.stdout.buffer.write(encode(reply).encode("utf-8") + b"\n")
            sys.stdout.buffer.flush()
