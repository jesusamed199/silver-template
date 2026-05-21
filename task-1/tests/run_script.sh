#!/bin/bash
### COMMON SETUP; DO NOT MODIFY ###
set -e

REPO="${SWE_REPO_ROOT:-/work/pyawips}"
if [ ! -d "$REPO" ]; then
  REPO="/app/repo-1"
fi

# --- CONFIGURE THIS SECTION ---
# Resolve Python project root for CWD only. Do NOT set PYTHONPATH to ${PY_ROOT}/src here:
# pyawips is already installed in system site-packages, and prepending the source tree
# shadows that install with a pre-`analysis/` copy, producing
# `ModuleNotFoundError: No module named 'pyawips.analysis'` at pytest collection time.
PY_ROOT="$REPO"
if [ -d "$REPO/pyawips/src" ]; then
  PY_ROOT="$REPO/pyawips"
elif [ -d "$REPO/src" ]; then
  PY_ROOT="$REPO"
fi

run_all_tests() {
  echo "Running all tests..."
  cd "$PY_ROOT"
  python3 -m pytest -vs /tests/parser.py 2>&1
}

run_selected_tests() {
  local test_files=("$@")
  echo "Running selected tests: ${test_files[*]}"
  cd "$PY_ROOT"
  python3 -m pytest -vs "${test_files[@]}" 2>&1
}
# --- END CONFIGURATION SECTION ---


### COMMON EXECUTION; DO NOT MODIFY ###

if [ $# -eq 0 ]; then
  run_all_tests
  exit $?
fi

if [[ "$1" == *","* ]]; then
  IFS=',' read -r -a TEST_FILES <<< "$1"
else
  TEST_FILES=("$@")
fi

run_selected_tests "${TEST_FILES[@]}"
