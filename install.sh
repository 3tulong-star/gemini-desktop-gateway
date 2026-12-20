#!/bin/sh
set -eu
cd "$(dirname "$0")"
mode=--install
codex_install=no
for flag in "$@"; do
    case "$flag" in
        --upgrade) mode=--upgrade ;;
        --codex) codex_install=yes ;;
        *) echo "Usage: ./install.sh [--upgrade] [--codex]" >&2; exit 2 ;;
    esac
done
name=gemini-desktop-gateway
bin="$HOME/.local/bin/gemini-gateway"
if [ "$codex_install" = yes ]; then
    command -v codex >/dev/null || { echo "Install the Codex CLI first." >&2; exit 1; }
    skill="${CODEX_HOME:-$HOME/.codex}/skills/$name"
    if [ -e "$skill" ] || [ -L "$skill" ]; then
        if [ -L "$skill" ] || ! diff -qr "skills/$name" "$skill" >/dev/null; then
            echo "Existing skill differs. Review it before installing." >&2
            exit 1
        fi
    fi
fi
/usr/bin/python3 -I build.py "$mode"
if [ "$codex_install" = yes ]; then
    if [ ! -e "$skill" ]; then
        mkdir -p "$(dirname "$skill")"
        cp -R "skills/$name" "$skill"
    fi
    if codex mcp get "$name" >/dev/null 2>&1; then
        echo "Existing MCP configuration preserved. Check with codex mcp get $name."
    else
        codex mcp add "$name" -- "$bin" mcp
    fi
fi
echo "Installed. Check your signed-in Gemini window with $bin doctor --window"
