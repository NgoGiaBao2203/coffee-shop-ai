#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"

cd "$PROJECT_DIR"

# Remove generated caches and coverage output (keeps .venv, .env and reports/)
echo "Cleaning caches..."
find . -path ./.venv -prune -o -type d -name __pycache__ -exec rm -rf {} +
rm -rf .pytest_cache .ruff_cache .coverage htmlcov
echo "Clean complete."
