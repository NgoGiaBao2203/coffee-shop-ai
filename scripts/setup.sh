#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
PYTHON="$PROJECT_DIR/.venv/bin/python"

cd "$PROJECT_DIR"

# Create .venv and install dependencies (run once)
if [[ ! -x "$PYTHON" ]]; then
  echo "Creating virtualenv..."
  if ! python3.12 -m venv .venv &> /dev/null; then
    # Ubuntu without the python3.12-venv package has no ensurepip
    rm -rf .venv
    python3.12 -m venv --without-pip .venv
    curl -sSfL https://bootstrap.pypa.io/get-pip.py | "$PYTHON" -I - -q
  fi
fi

echo "Installing dependencies..."
"$PYTHON" -m pip install -q -r requirements-dev.txt

[[ -f .env ]] || cp .env.example .env
echo "Setup complete. Fill DATABASE_URL and API_KEY in .env"
