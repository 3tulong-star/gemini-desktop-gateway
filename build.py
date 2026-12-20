"""Build an offline, executable Python archive. Only listed sources are shipped."""
import argparse
import os
from pathlib import Path
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parent
FILES = ("LICENSE", "NOTICE.md", "gateway/__init__.py", "gateway/cli.py", "gateway/api.py", "gateway/core.py",
         "gateway/mcp.py", "gateway/media.py", "gateway/vendor/file_panel.py",
         "gateway/desktop.py", "gateway/state.py", "gateway/vendor/__init__.py",
         "gateway/vendor/bridge_ax.py", "gateway/vendor/LICENSE")


def is_gateway(path):
    if path.is_symlink() or not path.is_file() or path.stat().st_uid != os.getuid():
        return False
    try:
        with zipfile.ZipFile(path) as old:
            return (old.read("__main__.py") == ENTRY and
                    {"gateway/core.py", "gateway/cli.py", "gateway/vendor/bridge_ax.py"} <= set(old.namelist()))
    except (KeyError, OSError, zipfile.BadZipFile):
        return False


ENTRY = b"from gateway.cli import main\nraise SystemExit(main())\n"


def build(target, upgrade=False):
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as d:
        tmp = Path(d) / "gemini-gateway"
        tmp.write_bytes(b"#!/usr/bin/python3 -I\n")
        with zipfile.ZipFile(tmp, "a") as archive:
            for name in sorted((*FILES, "__main__.py")):
                data = ENTRY if name == "__main__.py" else (ROOT / name).read_bytes()
                archive.writestr(zipfile.ZipInfo(name), data, compress_type=zipfile.ZIP_DEFLATED)
        tmp.chmod(0o755)
        if target.parent == ROOT / "dist" or (upgrade and is_gateway(target)):
            os.replace(tmp, target)
        else:
            try:
                os.link(tmp, target)
            except FileExistsError:
                raise SystemExit("Existing command left unchanged. Check it before using --upgrade: " + str(target))
    print(target)


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--install", action="store_true", help="install a new command in ~/.local/bin")
    ap.add_argument("--upgrade", action="store_true", help="replace a recognized installation")
    args = ap.parse_args()
    build((Path.home() / ".local/bin" if args.install or args.upgrade else ROOT / "dist") / "gemini-gateway",
          upgrade=args.upgrade)
