#!/bin/bash
# Installs Python dependencies so tests run in Claude Code cloud sessions.
set -euo pipefail

if [ "${CLAUDE_CODE_REMOTE:-}" != "true" ]; then
  exit 0
fi

cd "${CLAUDE_PROJECT_DIR:-.}"

if ! command -v uv >/dev/null; then
  python3 -m pip install --user uv
  export PATH="$HOME/.local/bin:$PATH"
fi

# Reinstall only when the lockfile, project file or this script changed.
# uv sync installs into .venv (git-ignored), so the hash file lives there.
hashes=.venv/.session-start.sha256
if ! sha256sum --check --status "$hashes" 2>/dev/null; then
  rm -f "$hashes"
  uv sync --frozen
  sha256sum .claude/hooks/session-start.sh pyproject.toml uv.lock .python-version > "$hashes" || rm -f "$hashes"
fi
