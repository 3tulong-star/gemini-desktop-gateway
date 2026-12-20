"""Bounded input, immutable snapshots and Gemini's native file panel."""
import base64
import binascii
from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import os
from pathlib import Path
import stat
import time
import uuid

from .core import ChatError
from .vendor.file_panel import FilePanel, ImageJobError

LIMIT = 32 * 1024 * 1024
COUNT = 4
MIME = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp",
        "video/mp4": ".mp4", "video/quicktime": ".mov", "application/pdf": ".pdf",
        "text/plain": ".txt", "text/markdown": ".md", "text/csv": ".csv",
        "application/json": ".json"}


@dataclass(frozen=True)
class Attachment:
    ext: str
    data: bytes

    def signature(self):
        return [self.ext, sha256(self.data).hexdigest()]


def checked(ext, data):
    ext = ".jpg" if ext == ".jpeg" else ext
    if ext not in MIME.values() or not data:
        raise ChatError("invalid_attachment")
    signatures = {".png": b"\x89PNG\r\n\x1a\n", ".jpg": b"\xff\xd8\xff", ".pdf": b"%PDF-"}
    if ext in signatures and not data.startswith(signatures[ext]):
        raise ChatError("invalid_attachment")
    if ext in (".mp4", ".mov") and data[4:8] != b"ftyp":
        raise ChatError("invalid_attachment")
    if ext == ".webp" and not (data.startswith(b"RIFF") and data[8:12] == b"WEBP"):
        raise ChatError("invalid_attachment")
    if ext in (".txt", ".md", ".csv", ".json"):
        if b"\0" in data:
            raise ChatError("invalid_attachment")
        try:
            data.decode("utf-8")
        except UnicodeError:
            raise ChatError("invalid_attachment") from None
    return Attachment(ext, data)


def inline(url, image_only=False):
    if not isinstance(url, str):
        raise ChatError("invalid_attachment")
    prefix, _, raw = url.partition(",")
    kinds = {"data:"+mime+";base64": ext for mime, ext in MIME.items()
             if not image_only or mime.startswith("image/")}
    if prefix not in kinds:
        raise ChatError("inline_data_required")
    try:
        data = base64.b64decode(raw, validate=True)
    except (binascii.Error, ValueError):
        raise ChatError("invalid_attachment") from None
    if len(data) > LIMIT:
        raise ChatError("input_too_large")
    return checked(kinds[prefix], data)


def open_file(path, root):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    if root is None:
        return os.open(path, flags)
    # MCP paths are relative to a host-selected directory. Never follow a link.
    if path.is_absolute() or not path.parts or any(part.startswith(".") for part in path.parts):
        raise ChatError("file_not_allowed")
    directory = os.open(root, flags | os.O_DIRECTORY)
    try:
        for folder in path.parts[:-1]:
            child = os.open(folder, flags | os.O_DIRECTORY, dir_fd=directory)
            os.close(directory)
            directory = child
        return os.open(path.name, flags, dir_fd=directory)
    finally:
        os.close(directory)


def snapshots(paths, root=None):
    if len(paths) > COUNT:
        raise ChatError("too_many_files")
    result, left = [], LIMIT
    for value in paths:
        if not isinstance(value, str) or not value or "\0" in value:
            raise ChatError("invalid_attachment")
        path = Path(value)
        try:
            fd = open_file(path, root)
            try:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or (root is not None and info.st_nlink != 1):
                    raise ChatError("file_not_allowed")
                if info.st_size > left:
                    raise ChatError("input_too_large")
                with os.fdopen(fd, "rb", closefd=False) as f:
                    data = f.read(left+1)
            finally:
                os.close(fd)
        except OSError:
            raise ChatError("file_not_allowed") from None
        left -= len(data)
        if left < 0:
            raise ChatError("input_too_large")
        result.append(checked(path.suffix.lower(), data))
    return result


@contextmanager
def staged(files, directory=None):
    paths = []
    try:
        batch = uuid.uuid4().hex[:16]
        for i, item in enumerate(files):
            path = (directory or Path.home()/"Downloads") / f"gdg-{batch}-{i+1}{item.ext}"
            with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
                paths.append(path)
                f.write(item.data)
        yield paths
    finally:
        for path in paths:
            path.unlink(missing_ok=True)


def verify_chips(panel, expected):
    if panel._current_attachments() != expected:
        raise ChatError("attachment_mismatch")


def upload(driver, pid, paths):
    panel = FilePanel(driver, pid)
    try:
        verify_chips(panel, [])
        names = []
        # Single selections preserve order even if the Finder sort order changes.
        for path in paths:
            panel.attach_files([path])
            names.append(path.name)
            verify_chips(panel, names)
        time.sleep(.35)
        verify_chips(panel, names)
    except ImageJobError as err:
        raise ChatError(err.code) from None
