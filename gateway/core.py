"""Request and response contract. No desktop or filesystem access."""
import json
import math
import re
from hashlib import sha256

NEON = "neon-medium"
HYDROGEN = "hydrogen-medium"
HELIUM = "helium-medium"
CARBON = "carbon-medium"
MODELS = (NEON, HYDROGEN, HELIUM, CARBON)
TEXT = {"type": "object", "properties": {"text": {"type": "string"}},
        "required": ["text"], "additionalProperties": False}


class ChatError(Exception):
    pass


def encode(obj):
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, allow_nan=False,
                      separators=(",", ":"))


def decode(raw, reason):
    def unique(pairs):
        if len(dict(pairs)) != len(pairs):
            raise ChatError(reason)
        return dict(pairs)

    try:
        obj = json.loads(raw, object_pairs_hook=unique)
        encode(obj).encode("utf-8")
        return obj
    except (ValueError, RecursionError, OverflowError):
        raise ChatError(reason) from None


def digest(data):
    return sha256(encode(data).encode("utf-8")).hexdigest()


def check_schema(spec, level=0):
    if not isinstance(spec, dict) or level > 16:
        raise ChatError("invalid_schema")
    kind = spec.get("type")
    allowed = {"type"}
    if level == 0 and kind != "object":
        raise ChatError("invalid_schema")
    if kind == "object":
        allowed.update(("properties", "required", "additionalProperties"))
        props, keys = spec.get("properties", {}), spec.get("required", [])
        if (not isinstance(props, dict) or not isinstance(keys, list) or
                not all(isinstance(k, str) and k in props for k in keys) or
                len(set(keys)) != len(keys) or
                not isinstance(spec.get("additionalProperties", True), bool)):
            raise ChatError("invalid_schema")
        for child in props.values():
            check_schema(child, level+1)
    elif kind == "array":
        allowed.add("items")
        check_schema(spec.get("items"), level+1)
    elif kind not in ("number", "integer", "boolean", "string", "null"):
        raise ChatError("invalid_schema")
    if set(spec) - allowed:
        raise ChatError("unsupported_schema_keyword")


def matches(obj, spec):
    kind = spec["type"]
    if kind == "object":
        props = spec.get("properties", {})
        return (isinstance(obj, dict) and all(k in obj for k in spec.get("required", []))
                and all(matches(v, props[k]) if k in props else spec.get("additionalProperties", True)
                        for k, v in obj.items()))
    if kind == "array":
        return isinstance(obj, list) and all(matches(v, spec["items"]) for v in obj)
    if kind == "number":
        return type(obj) is int or (type(obj) is float and math.isfinite(obj))
    return type(obj) is {"integer": int, "string": str, "boolean": bool, "null": type(None)}[kind]


def prompt(rid, text, schema):
    wrapper = {"type": "object", "additionalProperties": False,
               "required": ["request_id", "result"],
               "properties": {"request_id": {"type": "string", "enum": [rid]}, "result": schema}}
    msg = ("Answer the user request below. Return only plain JSON matching this schema. "
           "Keep the request_id unchanged.\n" + encode(wrapper) + "\n\n" + text)
    if len(msg.encode("utf-8")) > 96000:
        raise ChatError("input_too_large")
    return msg


def parse_answer(chunks, rid, schema):
    if len(chunks) < 2 or not any(rid in c for c in chunks[:-1]):
        raise ChatError("chat_changed")
    raw = re.sub(r"^\x60\x60\x60(?:json)?\s*|\s*\x60\x60\x60$", "", chunks[-1].strip(), flags=re.I)
    if len(raw.encode("utf-8")) > 1024 * 1024:
        raise ChatError("reply_too_large")
    result = decode(raw, "invalid_reply")
    if not isinstance(result, dict) or set(result) != {"request_id", "result"} or result["request_id"] != rid:
        raise ChatError("invalid_reply")
    if not matches(result["result"], schema):
        raise ChatError("schema_mismatch")
    return result["result"]
