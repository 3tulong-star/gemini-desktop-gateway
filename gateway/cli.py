"""Local commands. Only 'ask' and authenticated chat requests can send prompts."""
import argparse
import os
from pathlib import Path
import re
import sqlite3
import sys

from . import __version__, desktop, media
from .core import ChatError, MODELS, NEON, HYDROGEN, HELIUM, TEXT, check_schema, decode, encode
from .state import locked

HINTS = {
    "bind_failed": "Cannot listen on this port. Check that it is free or use --port.",
    "accessibility_required": "Enable Accessibility for the Python host in macOS System Settings.",
    "busy": "Move Gemini to the background and finish any manual input first.",
    "pending": "Inspect the active chat. Repeat the same command to resume polling.",
    "other_request_pending": "Check 'status'. Resume the earlier request or explicitly abandon its ID.",
    "chat_changed": "Return to the original Gemini chat before resuming.",
    "unverified_model": "Gemini reported a substitution. The response was not accepted.",
    "needs_attention": "Review the confirmation in Gemini manually.",
    "model_locked": "Gemini marks this model as locked or disabled. No prompt sent to it.",
    "model_access_unconfirmed": "Gemini did not confirm this model. Check availability in the app. No prompt sent to it.",
    "model_menu_not_open": "Gemini did not open the model menu. Check the window and try again.",
    "model_option_missing": "This model is absent from the Gemini menu. Choose a displayed model.",
    "key_conflict": "A different request already used this key. Use a new key for a new job.",
    "model_unavailable": "Check the Gemini model selector and UI language.",
    "chat_mode_required": "Open Chat mode in the main Gemini window.",
    "already_completed": "This key already completed. No duplicate request was sent.",
    "queue_timeout": "Another request owns the window. Try again later."
}


def parser():
    cli = argparse.ArgumentParser(prog="gemini-gateway", description="Unofficial macOS Gemini desktop gateway")
    cli.add_argument("--version", action="version", version=__version__)
    commands = cli.add_subparsers(dest="cmd", required=True)
    mcp = commands.add_parser("mcp", help="start an MCP server over stdio")
    mcp.add_argument("--allow-dir", type=Path, help="allow file input under this directory only")
    commands.add_parser("sessions", help="show local session names and retained turn counts")
    commands.add_parser("forget", help="remove the local history of a named session").add_argument("name")
    commands.add_parser("token", help="create or print the private local API token")
    server = commands.add_parser("serve", help="run the authenticated loopback HTTP API")
    server.add_argument("--port", type=int, default=8765)
    server.add_argument("--wait", type=int, default=60)
    server.add_argument("--timeout", type=int, default=235)
    doctor = commands.add_parser("doctor", help="check local prerequisites without sending anything")
    doctor.add_argument("--window", action="store_true", help="also check the existing Chat mode selector")
    commands.add_parser("status", help="show unresolved local request metadata")
    abandon = commands.add_parser("abandon", help="clear only the matching local pending marker")
    abandon.add_argument("id")
    ask = commands.add_parser("ask", help="send one request to the signed-in Gemini desktop app")
    ask.add_argument("text", nargs="?", help="prompt (default: read UTF-8 from stdin)")
    ask.add_argument("--model", choices=MODELS, default=NEON)
    ask.add_argument("--fallback", choices=[HYDROGEN, HELIUM], help="allow one explicit alternate model")
    ask.add_argument("--file", action="append", default=[], help="attach a local file (repeat up to four times)")
    ask.add_argument("--session", help="opt into storing and replaying recent text turns locally")
    ask.add_argument("--key", help="unique job key to suppress repeat submissions")
    ask.add_argument("--schema", type=Path, help="JSON object schema, supported subset only")
    ask.add_argument("--json", action="store_true", help="include the full receipt")
    ask.add_argument("--wait", type=int, default=60, help="window queue timeout in seconds")
    ask.add_argument("--timeout", type=int, default=235, help="reply polling budget in seconds")
    return cli


def run(args):
    if args.cmd == "mcp":
        from .mcp import serve_stdio
        return serve_stdio(args.allow_dir)
    if args.cmd in ("sessions", "forget"):
        with locked(0) as journal:
            print(encode({"sessions": journal.sessions()} if args.cmd == "sessions"
                         else {"removed": journal.forget(args.name)}))
        return 0
    if args.cmd == "token":
        from .api import token
        print(token())
        return 0
    if args.cmd == "doctor":
        info = desktop.doctor()
        missing = [k for k in ("macos", "app_installed", "accessibility") if not info[k]]
        if info["screen_locked"]:
            missing.append("screen_locked")
        if args.window and not missing:
            with locked(0):
                info["selector"] = desktop.probe_window()
        print(encode({"version": __version__, **info, "missing": missing}))
        return 1 if missing else 0
    if args.cmd in ("status", "abandon"):
        with locked(0) as journal:
            if args.cmd == "abandon":
                journal.clear(args.id)
            row = journal.pending()
            print(encode({"pending": {k: row[k] for k in ("id", "model", "started", "retried")} if row else None}))
        return 0
    if not (0 <= args.wait <= 3600 and 1 <= args.timeout <= 1800):
        raise ChatError("invalid_timeout")
    if args.cmd == "serve":
        from .api import serve
        return serve(args.port, args.wait, args.timeout)
    if args.key is not None and not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", args.key):
        raise ChatError("invalid_key")
    if args.fallback and args.model != NEON:
        raise ChatError("invalid_fallback")
    text = args.text
    if text is None:
        if sys.stdin.isatty():
            raise ChatError("missing_prompt")
        text = sys.stdin.buffer.read(96001).decode("utf-8")
    if len(text.encode("utf-8")) > 96000 or not text.strip() or "\0" in text:
        raise ChatError("invalid_prompt")
    schema = TEXT
    if args.schema:
        with args.schema.open("rb") as f:
            raw = f.read(48001)
        if len(raw) > 48000:
            raise ChatError("schema_too_large")
        schema = decode(raw.decode("utf-8"), "invalid_schema")
        check_schema(schema)
    with locked(args.wait) as journal:
        receipt = desktop.ask(journal, text, schema, args.model, args.fallback, args.key, args.timeout,
                              files=media.snapshots(args.file), session=args.session)
    if args.json:
        print(encode(receipt))
    else:
        if receipt["fallback_used"]:
            print("Selected model: " + receipt["selected_model"], file=sys.stderr)
        print(encode(receipt["result"]) if args.schema else receipt["result"]["text"])
    return 0


def main():
    os.umask(0o077)
    try:
        return run(parser().parse_args())
    except ChatError as exc:
        code = str(exc)
    except UnicodeError:
        code = "invalid_utf8"
    except (OSError, sqlite3.Error):
        code = "local_io_error"
    except KeyboardInterrupt:
        code = "interrupted"
    except Exception:
        code = "driver_error"
    print(encode({"error": code, "hint": HINTS.get(code, "Check Gemini and run gemini-gateway status.")}),
          file=sys.stderr)
    return 130 if code == "interrupted" else 1
