#!/usr/bin/env bash
# Every quality gate, in the order CI runs them. "Green" means this exits 0.
#
#   scripts/check.sh            format check, lint, types, unit tests (with tests/test_docs.py)
#   scripts/check.sh --fix      format the code first, then check
#
# It uses the tools in .venv when there is one (python -m venv .venv && .venv/bin/pip install -e '.[dev]').
# The integration suite is not run here: it needs Docker and the internet (docs/development/testing.md).
set -euo pipefail
cd "$(dirname "$0")/.."
[ -x .venv/bin/python ] && export PATH="$PWD/.venv/bin:$PATH"

step() { printf '\n==> %s\n' "$*"; }

if [ "${1:-}" = "--fix" ]; then
    step "format"
    scripts/format.sh
fi
step "format check (ruff format, import order)"
scripts/format.sh --check
step "lint (ruff check)"
ruff check outpost tests
step "types (pyright)"
pyright
step "unit tests and docs links (pytest)"
python -m pytest -q
printf '\nall checks passed\n'
