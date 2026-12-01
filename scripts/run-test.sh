#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(dirname "$SCRIPT_DIR")"
PYTHON="$PROJECT_DIR/.venv/bin/python"

cd "$PROJECT_DIR"

# Run all tests with coverage (must be 100%). Unit tests mock the database.
# Integration tests also run when TEST_DATABASE_URL points to an EMPTY, disposable DB:
#   TEST_DATABASE_URL=postgresql+psycopg2://user:pass@localhost:5432/empty_db bash scripts/run-test.sh
COVERAGE_ARGS=(--cov --cov-report=term --cov-report=html --cov-fail-under=100)
if [[ -z "${TEST_DATABASE_URL:-}" ]]; then
  echo "TEST_DATABASE_URL not set: integration tests are skipped."
fi

echo "Cleaning previous coverage..."
rm -rf .coverage htmlcov

echo "Running tests..."
STATUS=0
"$PYTHON" -m pytest "${COVERAGE_ARGS[@]}" "$@" || STATUS=$?

echo "Tests completed."

echo "Opening coverage report..."
REPORT_PATH="$PROJECT_DIR/htmlcov/index.html"

# Check if running on WSL
if grep -qi microsoft /proc/version &> /dev/null; then
  # Convert WSL path to Windows path and open with Windows default browser
  WINDOWS_PATH=$(wslpath -w "$REPORT_PATH")
  cmd.exe /c "start $WINDOWS_PATH" 2>/dev/null || echo "Coverage report generated at: $REPORT_PATH"
elif command -v xdg-open &> /dev/null; then
  xdg-open "$REPORT_PATH"
elif command -v open &> /dev/null; then
  open "$REPORT_PATH"
else
  echo "Coverage report generated at: $REPORT_PATH"
fi

exit "$STATUS"
