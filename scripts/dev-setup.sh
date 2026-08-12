#!/usr/bin/env bash
# Set up a local dev environment: venv, editable install, dev dependencies.
set -euo pipefail
cd "$(dirname "$0")/.."

if [ ! -d .venv ]; then
  python3 -m venv .venv
fi

source .venv/bin/activate
pip install -q --upgrade pip
pip install -q -e ".[dev]" ruff

echo "Done. Activate with: source .venv/bin/activate"
echo "Run tests with:      pytest tests/"
echo "Run lint with:       ruff check src/ tests/"
