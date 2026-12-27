#!/usr/bin/env bash
# Phase 1 converge: build the sandbox once (assert cache hit), then run each variant in
# Docker and check the process exit code, the result contract and the evidence on disk.
set -u -o pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PY="${PYTHON:-$HOME/.varmistin/venv/bin/python}"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/varmistin-converge.XXXXXX")"
COLD=0
if [ "${1:-}" = "--cold" ]; then
  COLD=1
  shift
fi
VARIANTS=("$@")
if [ ${#VARIANTS[@]} -eq 0 ]; then
  VARIANTS=(clean charge reload)
fi

APPLIED=""
COLD_HOME=""
if [ "$COLD" -eq 1 ]; then
  COLD_HOME="$(mktemp -d "${TMPDIR:-/tmp}/varmistin-home.XXXXXX")"
  export VARMISTIN_HOME="$COLD_HOME"
fi
VEDIR="${VARMISTIN_HOME:-$HOME/.varmistin}"

declare -A PATCHES=( [charge]=charge-100 [reload]=reload-loses-discount )
declare -A EXPECTED=( [clean]=0 [charge]=2 [reload]=2 )

cleanup() {
  if [ -n "$APPLIED" ]; then
    patch -R -p1 -s --forward --no-backup-if-mismatch < "demo/shop/patches/$APPLIED.patch" || true
  fi
  rm -rf "$TMP"
  if [ -n "$COLD_HOME" ]; then
    rm -rf "$COLD_HOME"
  fi
}
trap cleanup EXIT

apply_patch() { patch -p1 -s --forward --no-backup-if-mismatch < "demo/shop/patches/$1.patch"; }
revert_patch() { patch -R -p1 -s --forward --no-backup-if-mismatch < "demo/shop/patches/$1.patch"; }

check_result() {
  "$PY" - "$1" "$2" "$3" "$4" "$VEDIR" <<'PY'
import json
import sys
from pathlib import Path

result_path, code, expected, name, home = (
    sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), sys.argv[4], Path(sys.argv[5]))
result = json.loads(Path(result_path).read_text())
run_dir = home / "runs" / result["run_id"]
manifest = json.loads((run_dir / "manifest.json").read_text())
scenario = next((s for s in result["scenarios"] if s["id"] == "checkout-save20"), None)
scenario_dir = run_dir / "scenarios" / "checkout-save20"
problems = []
if code != expected:
    problems.append(f"process exit {code} != {expected}")
if result["exit_code"] != expected:
    problems.append(f"result exit {result['exit_code']} != {expected}")
if scenario is None:
    problems.append("checkout-save20 missing from result")
    scenario = {"criteria": [], "outcome": None}
if manifest["env"]["setup_runs"] != 0:
    problems.append(f"setup ran in test phase: {manifest['env']['setup_runs']}")
if manifest["env"].get("network") != "internal":
    problems.append(f"network {manifest['env'].get('network')} != internal")
selftest = manifest.get("selftest") or {}
if not selftest.get("ok"):
    problems.append(f"selftest leaks: {selftest.get('leaks')}")
for rel in ("screenshots/e1.png", "screenshots/e2.png", "screenshots/e3.png",
            "video.webm", "trace.zip", "scenario.yaml", "runner-result.json"):
    if not (scenario_dir / rel).is_file():
        problems.append(f"missing evidence {rel}")
revision = manifest["revision"]
outcomes = {s["id"]: s["outcome"] for s in result["scenarios"]}
criteria = [c["outcome"] for s in result["scenarios"] for c in s["criteria"]]
if expected == 0:
    if result["outcome"] != "passed" or any(o != "passed" for o in outcomes.values()):
        problems.append(f"clean run not fully passed: {result['outcome']} {outcomes}")
    if any(o != "passed" for o in criteria):
        problems.append(f"clean run has non-passing criteria: {criteria}")
    if revision["dirty"] is not False:
        problems.append("clean run revision.dirty is not false")
    if revision["patch_sha256"]:
        problems.append("clean run has a patch_sha256")
    if (run_dir / "fix-prompt.md").exists():
        problems.append("clean run wrote a fix-prompt")
else:
    if outcome := outcomes.get("checkout-save20"):
        if outcome != "bugs":
            problems.append(f"bug run scenario outcome {outcome} != bugs")
    if not any(c["outcome"] == "bugs" for c in scenario["criteria"]):
        problems.append("bug run has no bug criterion in checkout-save20")
    if revision["dirty"] is not True or not revision["patch_sha256"]:
        problems.append("bug run does not record the dirty patch")
    if not (run_dir / "fix-prompt.md").is_file():
        problems.append("bug run did not write fix-prompt.md")
print(json.dumps({"name": name, "outcome": result["outcome"], "run_id": result["run_id"],
                  "timings": manifest.get("timings"), "evidence_dir": str(scenario_dir)}))
sys.exit(1 if problems else 0)
PY
}

if ! "$PY" -c 'import varmistin' 2>/dev/null; then
  echo "FAIL: varmistin not importable with $PY (run make install)" >&2
  exit 1
fi

echo "== env build (cold or cache)"
for attempt in 1 2; do
  if ! "$PY" -m varmistin env build --repo . --json >"$TMP/build$attempt.json" 2>"$TMP/build$attempt.err"; then
    echo "FAIL: env build attempt $attempt" >&2
    cat "$TMP/build$attempt.err" >&2
    exit 1
  fi
done
if ! "$PY" - "$TMP/build2.json" <<'PY'
import json, sys
build = json.loads(open(sys.argv[1]).read())
print(f"build 2: {build['state']} in {build['seconds']} s (setup runs {build['setup_runs']})")
sys.exit(0 if build["state"] == "cache hit" else 1)
PY
then
  echo "FAIL: second env build was not a cache hit" >&2
  exit 1
fi

SUMMARY=()
for name in "${VARIANTS[@]}"; do
  if [ -z "${EXPECTED[$name]:-}" ]; then
    echo "FAIL: unknown variant '$name' (clean|charge|reload)" >&2
    exit 1
  fi
  patch_file="${PATCHES[$name]:-}"
  if [ -n "$patch_file" ]; then
    apply_patch "$patch_file" || { echo "FAIL: cannot apply $patch_file" >&2; exit 1; }
    APPLIED="$patch_file"
  fi
  out="$TMP/$name.json"
  started=$(date +%s)
  "$PY" -m varmistin verify --json --repo . >"$out" 2>"$TMP/$name.err"
  code=$?
  elapsed=$(( $(date +%s) - started ))
  if [ -n "$APPLIED" ]; then
    revert_patch "$APPLIED" || { echo "FAIL: cannot revert $APPLIED" >&2; exit 1; }
    APPLIED=""
  fi
  if ! checked="$(check_result "$out" "$code" "${EXPECTED[$name]}" "$name")"; then
    echo "FAIL: $name (verify process exit $code)" >&2
    cat "$TMP/$name.err" >&2
    exit 1
  fi
  SUMMARY+=("$name: verify exit $code in ${elapsed}s $(echo "$checked" | "$PY" -c 'import json,sys; d=json.load(sys.stdin); print(d["outcome"], d["run_id"], d["evidence_dir"])')")
  echo "PASS: $name -> $checked (${elapsed}s)"
done

printf '%s\n' "${SUMMARY[@]}"
echo CONVERGED
