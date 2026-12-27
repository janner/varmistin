#!/usr/bin/env bash
# Phase 2 converge: a coupon-logic diff -> generated scenario -> same-run verdict -> approve.
# Needs OpenRouter (OPENROUTER_API_KEY in env or ~/.hermes/.env) and a built environment.
set -u -o pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

PY="${PYTHON:-$HOME/.varmistin/venv/bin/python}"
VEDIR="${VARMISTIN_HOME:-$HOME/.varmistin}"
export VARMISTIN_ENV_FILE="${VARMISTIN_ENV_FILE:-$HOME/.hermes/.env}"
TMP="$(mktemp -d "${TMPDIR:-/tmp}/varmistin-generate.XXXXXX")"
APPLIED=""

cleanup() {
  if [ -n "$APPLIED" ]; then
    patch -R -p1 -s --forward --no-backup-if-mismatch < "demo/shop/patches/$APPLIED.patch" || true
  fi
  rm -rf "$TMP"
}
trap cleanup EXIT

if [ -n "$(git status --porcelain)" ]; then
  echo "FAIL: working tree is dirty; commit before the generate converge" >&2
  exit 1
fi
if ! "$PY" -c 'import varmistin' 2>/dev/null; then
  echo "FAIL: varmistin not importable with $PY (run make install)" >&2
  exit 1
fi

echo "== generation run on a coupon-logic diff (charge-100)"
patch -p1 -s --forward --no-backup-if-mismatch < demo/shop/patches/charge-100.patch \
  || { echo "FAIL: cannot apply charge-100" >&2; exit 1; }
APPLIED="charge-100"
"$PY" -m varmistin verify --generate --json --repo . >"$TMP/run.json" 2>"$TMP/run.err"
code=$?
patch -R -p1 -s --forward --no-backup-if-mismatch < demo/shop/patches/charge-100.patch \
  || { echo "FAIL: cannot revert charge-100" >&2; exit 1; }
APPLIED=""
if [ "$code" -ne 2 ]; then
  echo "FAIL: verify exit $code != 2" >&2
  cat "$TMP/run.err" >&2
  exit 1
fi

"$PY" - "$TMP/run.json" "$VEDIR" "$ROOT" <<'PY'
import json
import sys
from pathlib import Path

result_path, home, root = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
result = json.loads(result_path.read_text())
run_dir = home / "runs" / result["run_id"]
manifest = json.loads((run_dir / "manifest.json").read_text())
problems = []


def check(condition, message):
    if not condition:
        problems.append(message)


accepted = manifest["generation"]["accepted"]
check(bool(accepted), "no scenario was accepted by the generator")
check(result["outcome"] == "bugs", f"run outcome {result['outcome']} != bugs")
check(manifest["change_map"]["material"] is True, "change map says the diff is not material")
check(manifest["change_map"]["driver"] == "browser", "driver is not browser")
check(manifest["usage"]["llm_calls"] >= 1, "no LLM call was recorded")
check(manifest["usage"]["eur"] > 0, "cost is zero")
check(manifest["usage"]["input_tokens"] > 0, "no input tokens recorded")

generated = [s for s in result["scenarios"] if s["proposed"]]
check(len(generated) == len(accepted), "accepted and proposed scenarios differ")
bug_scenarios = []
for scenario in generated:
    proposed_path = run_dir / "proposed-scenarios" / f"{scenario['id']}.yaml"
    check(proposed_path.is_file(), f"proposed scenario for {scenario['id']} is missing")
    if not proposed_path.is_file():
        continue
    import yaml
    proposed = yaml.safe_load(proposed_path.read_text())
    charge_ids = {item["id"] for item in proposed["expected"]
                  if "charge" in item["ears"].lower()}
    bug_criteria = [c for c in scenario["criteria"] if c["outcome"] == "bugs"]
    if bug_criteria and charge_ids & {c["id"] for c in bug_criteria}:
        bug_scenarios.append(scenario["id"])
    for criterion in bug_criteria:
        check(criterion.get("observed"), f"{scenario['id']}/{criterion['id']} has no observed")
        for rel in criterion["evidence"]:
            check((run_dir / rel).is_file(), f"missing evidence {rel}")
check(bool(bug_scenarios), "no generated scenario caught the charge behaviour (E2)")

check((run_dir / "fix-prompt.md").is_file(), "fix-prompt.md missing")
prompt = (run_dir / "fix-prompt.md").read_text() if (run_dir / "fix-prompt.md").is_file() else ""
for scenario_id in bug_scenarios:
    check(scenario_id in prompt, f"fix-prompt does not name {scenario_id}")

audit = home / "audit.jsonl"
rows = [json.loads(line) for line in audit.read_text().splitlines() if line.strip()] \
    if audit.is_file() else []
matching = [row for row in rows if row.get("run_id") == result["run_id"]]
check(bool(matching), "no audit rows for this run")
for row in matching:
    check("prompt" not in row, "audit row carries prompt content")
    check(row["purpose"].startswith("generate"), f"unexpected purpose {row['purpose']}")

if problems:
    print("PROBLEMS: " + "; ".join(problems), file=sys.stderr)
print(json.dumps({
    "run_id": result["run_id"],
    "generated": [s["id"] for s in generated],
    "outcome": result["outcome"],
    "cost_eur": manifest["usage"]["eur"],
    "llm_calls": manifest["usage"]["llm_calls"],
    "run_dir": str(run_dir),
}))
sys.exit(1 if problems else 0)
PY
if [ $? -ne 0 ]; then
  echo "FAIL: generated run invariants" >&2
  exit 1
fi

RUN_ID="$("$PY" -c 'import json,sys; print(json.load(open(sys.argv[1]))["run_id"])' "$TMP/run.json")"
SCENARIO_ID="$("$PY" - "$TMP/run.json" "$VEDIR" <<'PY'
import json, sys
from pathlib import Path
result = json.loads(Path(sys.argv[1]).read_text())
manifest = json.loads((Path(sys.argv[2]) / "runs" / result["run_id"] / "manifest.json").read_text())
print(manifest["generation"]["accepted"][0])
PY
)"

echo "== approval path into a throwaway library copy"
git archive HEAD | tar -x -C "$TMP"
"$PY" -m varmistin scenarios approve "$RUN_ID" "$SCENARIO_ID" --repo "$TMP" --home "$VEDIR" \
  || { echo "FAIL: scenarios approve" >&2; exit 1; }
"$PY" - "$TMP" "$SCENARIO_ID" <<'PY'
import json, sys
from pathlib import Path
from varmistin.scenario import load_scenario, read_approvals, scenario_hash

repo, scenario_id = Path(sys.argv[1]), sys.argv[2]
path = repo / ".varmistin" / "scenarios" / f"{scenario_id}.yaml"
approvals = read_approvals(repo / ".varmistin" / "approved.json")
assert path.is_file(), f"approved scenario missing: {path}"
assert approvals[scenario_id] == scenario_hash(path), "approval hash mismatch"
loaded = load_scenario(path, approvals)
assert loaded["doc"]["id"] == scenario_id
print(f"approved {scenario_id} ({loaded['hash'][:20]})")
PY

echo "GENERATED: $SCENARIO_ID approved from run $RUN_ID"
