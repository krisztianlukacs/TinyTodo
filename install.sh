#!/bin/sh
# TinyTodo installer — run it in the root of the repository you want to equip:
#
#   curl -fsSL https://raw.githubusercontent.com/krisztianlukacs/TinyTodo/main/install.sh | sh
#
# It downloads tinytodo.py into .tinytodo/ and runs its idempotent `install`
# step (creates .todo/, the AGENTS.md rule block, the MCP config and the
# Claude Code hooks). Re-running it upgrades an existing installation.
#
# Environment:
#   TINYTODO_REF   git ref to download from (default: main; pin a tag for reproducible installs)
#   TINYTODO_REPO  GitHub owner/repo (default: krisztianlukacs/TinyTodo)
#   TINYTODO_SRC   use this local tinytodo.py instead of downloading (offline installs, tests)
# Any arguments are passed to `tinytodo.py install` (e.g. --gemini, --no-claude-hooks).
set -eu

TINYTODO_REF="${TINYTODO_REF:-main}"
TINYTODO_REPO="${TINYTODO_REPO:-krisztianlukacs/TinyTodo}"
URL="https://raw.githubusercontent.com/${TINYTODO_REPO}/${TINYTODO_REF}/tinytodo.py"

if ! command -v python3 >/dev/null 2>&1; then
    echo "tinytodo: python3 not found. Follow the manual steps in INSTALL.md instead." >&2
    exit 2
fi
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
    echo "tinytodo: python3 is older than 3.11 (TinyTodo needs tomllib). Upgrade Python or follow INSTALL.md." >&2
    exit 2
fi

mkdir -p .tinytodo
TMP=".tinytodo/tinytodo.py.download"
trap 'rm -f "$TMP"' EXIT

if [ -n "${TINYTODO_SRC:-}" ]; then
    cp "$TINYTODO_SRC" "$TMP"
elif command -v curl >/dev/null 2>&1; then
    curl -fsSL "$URL" -o "$TMP"
elif command -v wget >/dev/null 2>&1; then
    wget -q -O "$TMP" "$URL"
else
    echo "tinytodo: neither curl nor wget is available. Copy tinytodo.py to .tinytodo/ by hand (see INSTALL.md)." >&2
    exit 2
fi

# Refuse anything that is not the TinyTodo script (an HTML error page, a truncated download).
if ! grep -q '^__version__ = ' "$TMP" || ! python3 -c 'import sys; compile(open(sys.argv[1], encoding="utf-8").read(), sys.argv[1], "exec")' "$TMP"; then
    echo "tinytodo: the downloaded file is not a valid tinytodo.py ($URL)." >&2
    exit 1
fi

# Run the install step from the downloaded copy; it copies itself into .tinytodo/tinytodo.py.
python3 "$TMP" install "$@"
