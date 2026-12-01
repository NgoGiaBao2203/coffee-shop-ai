#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
PYTHON="$PROJECT_DIR/.venv/bin/python"

cd "$PROJECT_DIR"

# Train once and store the forecast
"$PYTHON" -m app.cli init-db
"$PYTHON" -m app.cli train
