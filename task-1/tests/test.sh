#!/bin/bash
set -uo pipefail

LOGS_DIR="${LOGS_DIR:-${HARBOR_LOGS_DIR:-/logs/verifier}}"

# Harbor runs the verifier as `bash -ic 'bash /tests/test.sh | tee …'`; bootstrap rewards immediately so
# RewardFileNotFoundError cannot occur if the pipeline subshell or trap ordering misbehaves on the runner.
mkdir -p "$LOGS_DIR" || exit 1
printf '0\n' >"${LOGS_DIR}/reward.txt" || exit 1
printf '{"overall_score": 0.0}\n' >"${LOGS_DIR}/reward.json" || exit 1

# #region agent log
_dbg_emit() {
  HID="$1"
  LOC="$2"
  MSG="$3"
  export HID LOC MSG LOGS_DIR
  python3 -c '
import json, os, pathlib, time
logs = os.environ.get("LOGS_DIR", "/logs/verifier")
payload = {
    "sessionId": "c0a72c",
    "timestamp": int(time.time() * 1000),
    "hypothesisId": os.environ["HID"],
    "location": os.environ["LOC"],
    "message": os.environ["MSG"],
    "data": {},
}
line = json.dumps(payload) + "\n"
paths = [pathlib.Path(logs) / "debug-c0a72c.ndjson"]
ws = pathlib.Path("/Users/machine/Documents/AQ/silver/.cursor/debug-c0a72c.log")
paths.append(ws)
for p in paths:
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        open(p, "a").write(line)
    except OSError:
        pass
' || true
}
# #endregion

_dbg_emit H2 entry_start "LOGS_DIR=${LOGS_DIR}"

cleanup_and_reward() {
    local exit_code=$?
    LOGS_DIR="${LOGS_DIR:-${HARBOR_LOGS_DIR:-/logs/verifier}}"
    # #region agent log
    _dbg_emit H1 cleanup_trap_enter "exit_code=${exit_code} LOGS_DIR=${LOGS_DIR}"
    # #endregion
    mkdir -p "$LOGS_DIR" || true
    local ow="0"
    [ "${exit_code}" -eq 0 ] && ow="1.0" || ow="0.0"
    printf '%s\n' "${ow%%.*}" >"${LOGS_DIR}/reward.txt"
    printf '{"overall_score": %s}\n' "$ow" >"${LOGS_DIR}/reward.json"
    # #region agent log
    _rw_ck=""
    _rw_ck="$(LOGS_DIR="$LOGS_DIR" python3 -c '
import json, os, pathlib
d = pathlib.Path(os.environ["LOGS_DIR"])
out = {}
for name in ("reward.txt", "reward.json"):
    p = d / name
    out[name] = {"exists": p.is_file(), "size": p.stat().st_size if p.is_file() else -1}
print(json.dumps(out))
' 2>/dev/null)" || true
    _dbg_emit H3 post_reward_stat "reward_ck=${_rw_ck:-{}}"
    # #endregion
    rm -f "${STDOUT_LOG:-}" "${STDERR_LOG:-}" 2>/dev/null || true
    exit "${exit_code}"
}
STDOUT_LOG=$(mktemp)
STDERR_LOG=$(mktemp)
export STDOUT_LOG STDERR_LOG
trap cleanup_and_reward EXIT

if [ -d "/work/pyawips" ]; then
  export SWE_REPO_ROOT="${SWE_REPO_ROOT:-/work/pyawips}"
elif [ -d "/app/repo-1" ]; then
  export SWE_REPO_ROOT="${SWE_REPO_ROOT:-/app/repo-1}"
else
  echo "ERROR: expected /work/pyawips or /app/repo-1"
  exit 1
fi

cd "$SWE_REPO_ROOT" || exit 1

BEFORE_CMD=$(python3 -c "
import json
with open('/tests/config.json') as f:
    cfg = json.load(f)
cmd = (cfg.get('before_repo_set_cmd') or '').strip()
if cmd:
    print(cmd)
" 2>/dev/null || echo "")

if [ -n "${VERIFY_SKIP_REPO_RESET:-}" ]; then
  echo "Skipping before_repo_set_cmd (VERIFY_SKIP_REPO_RESET set; preserves agent workspace)"
elif [ -n "$BEFORE_CMD" ] && [ -d "$SWE_REPO_ROOT/.git" ]; then
  echo "Running before_repo_set_cmd"
  eval "$BEFORE_CMD" || {
    echo "ERROR: before_repo_set_cmd failed"
    exit 1
  }
elif [ -n "$BEFORE_CMD" ]; then
  echo "Skipping before_repo_set_cmd (no git repo at SWE_REPO_ROOT)"
fi

python3 -c "
import json, shutil, subprocess, sys, tempfile
with open('/tests/config.json') as f:
    cfg = json.load(f)
patch = cfg.get('test_patch', '')
if patch and shutil.which('git'):
    with tempfile.NamedTemporaryFile(mode='w', suffix='.patch', delete=False) as pf:
        pf.write(patch)
        pf.flush()
        r = subprocess.run(['git', 'apply', '--verbose', pf.name], capture_output=True, text=True)
        if r.returncode != 0:
            print(f'WARNING: test_patch apply failed: {r.stderr}', file=sys.stderr)
        else:
            print('Applied test_patch successfully')
elif patch:
    print('Skipping test_patch apply (git not available)')
" 2>&1 || true

# Sync /tests/parser.py with the freshly-patched copy.
# Rationale: Harbor uploads /tests once per task (cached server-side); if that upload predates the
# current config.json, /tests/parser.py is stale but config.json.test_patch and
# config.json.(fail|pass)_to_pass are fresh. Overlaying /tests/parser.py from the just-applied patch
# guarantees pytest collects exactly the tests required by config.json on every trial.
# The overlay is a no-op when the two files are already identical.
if [ -f "${SWE_REPO_ROOT}/tests/parser.py" ]; then
  if ! cmp -s "${SWE_REPO_ROOT}/tests/parser.py" /tests/parser.py 2>/dev/null; then
    cp -f "${SWE_REPO_ROOT}/tests/parser.py" /tests/parser.py 2>/dev/null \
      && echo "Overlaid /tests/parser.py with freshly-patched copy from SWE_REPO_ROOT" \
      || echo "WARNING: failed to overlay /tests/parser.py (read-only?); trial may miss tests added after last /tests upload"
  fi
fi

TEST_FILES=$(python3 -c "
import json
with open('/tests/config.json') as f:
    cfg = json.load(f)
tf = cfg.get('selected_test_files_to_run') or []
if isinstance(tf, str):
    import json as _j
    tf = _j.loads(tf)
print(','.join(tf))
" 2>/dev/null || echo "")

set +e
if [ -n "$TEST_FILES" ]; then
    bash /tests/run_script.sh "$TEST_FILES" >"$STDOUT_LOG" 2>"$STDERR_LOG"
else
    bash /tests/run_script.sh >"$STDOUT_LOG" 2>"$STDERR_LOG"
fi
set -e

python3 /tests/parser.py "$STDOUT_LOG" "$STDERR_LOG" /tmp/output.json

if [ ! -f /tmp/output.json ]; then
    echo "ERROR: Parser did not generate output.json"
    echo "=== STDOUT ==="
    cat "$STDOUT_LOG"
    echo "=== STDERR ==="
    cat "$STDERR_LOG"
    exit 1
fi
mkdir -p "$LOGS_DIR"
cp /tmp/output.json "${LOGS_DIR}/output.json" 2>/dev/null || true
cp "$STDOUT_LOG" "${LOGS_DIR}/run-script-stdout.txt" 2>/dev/null || true
cp "$STDERR_LOG" "${LOGS_DIR}/run-script-stderr.txt" 2>/dev/null || true

python3 << 'PYEOF'
import ast
import json
import sys

with open('/tmp/output.json') as f:
    results = json.load(f)
with open('/tests/config.json') as f:
    cfg = json.load(f)


def parse_tests(x):
    if isinstance(x, str):
        try:
            return json.loads(x)
        except json.JSONDecodeError:
            pass
        try:
            return ast.literal_eval(x)
        except (ValueError, SyntaxError):
            return []
    return x or []


ftp = set(parse_tests(cfg.get('fail_to_pass')))
ptp = set(parse_tests(cfg.get('pass_to_pass')))
passed = set()
for t in results.get('tests', []):
    if t.get('status') == 'PASSED':
        passed.add(t.get('name', ''))

required = ftp | ptp
ok = required <= passed

print(f'Required tests: {len(required)}')
print(f'Passed tests: {len(passed)}')
print(f'Required tests that passed: {len(required & passed)}')
if ok:
    print('\nRESULT: PASSED')
    sys.exit(0)
missing = required - passed
print(f'\nRESULT: FAILED\nMissing tests: {sorted(missing)}')
sys.exit(1)
PYEOF
