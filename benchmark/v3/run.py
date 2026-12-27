"""Varmistin benchmark v3: 12 seeded bugs + a clean baseline (design 15 §1-3).

v3 reruns the v2 protocol with one change: the generator now validates every criterion on the
clean tree before the freeze (prompt version 6). A criterion that already fails without the
patch is a false bug, so it is dropped instead of being frozen; the check round runs before the
gate and never sees the base results. Every failure is recorded in `frozen/index.json`.
v1 (`benchmark/`) and v2 (`benchmark/v2/`) are frozen and never edited from here: this directory
carries its own freeze, runs and results.

    python benchmark/v3/run.py generate   # diff -> ChangeMap -> scenarios + base gate -> v3/frozen
    git add benchmark/v3 && git commit    # the freeze is a commit; nobody edits it after that
    python benchmark/v3/run.py run        # 2 rounds x (12 bug runs + 1 baseline run)
    python benchmark/v3/run.py report     # v3/result.json, result.csv, scenarios.csv

The generator is the production path (`repo_analysis.analyze` -> `generator.generate` with the
same model, prompt and gates as `varmistin verify --generate`); only the orchestration is
benchmark-specific. The base gate is the same `varmistin verify` run as a measurement run, only
on the unmodified tree, before the freeze. Runs go through `varmistin verify` in the Docker
sandbox, exactly as the service does. Never run both phases in one go: `run` refuses frozen
files whose hash changed.
"""

from __future__ import annotations

import argparse
import copy
import csv
import hashlib
import json
import platform
import shutil
import statistics
import subprocess
import sys
import time
import tomllib
from datetime import UTC, datetime
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parent.parent.parent
BENCH = ROOT / "benchmark" / "v3"
FROZEN = BENCH / "frozen"
WORK = BENCH / ".work"
PY = sys.executable
SCENARIOS = ROOT / ".varmistin/scenarios"
APPROVALS = ROOT / ".varmistin/approved.json"
BUG_PREFIX = "bench-"


def iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def sha256(path: Path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def git(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", "-C", str(ROOT), *args], capture_output=True, text=True)


def require_clean_tree() -> None:
    """Generation reads `git diff` plus untracked files: any stray file would enter the diff."""
    dirty = [line for line in git("status", "--porcelain").stdout.splitlines() if line.strip()]
    if dirty:
        raise SystemExit("working tree is dirty; commit first:\n" + "\n".join(dirty))


def config() -> dict:
    return tomllib.loads((BENCH / "variants.toml").read_text())


def variants() -> list[dict]:
    return config()["variants"]


def apply_patch(variant: dict) -> None:
    path = ROOT / variant["patch"]
    proc = subprocess.run(["git", "-C", str(ROOT), "apply", str(path)],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        raise SystemExit(f"cannot apply {path}: {proc.stderr}")


def revert_patch(variant: dict) -> None:
    path = ROOT / variant["patch"]
    subprocess.run(["git", "-C", str(ROOT), "apply", "-R", str(path)],
                   capture_output=True, text=True)


def saved_summary(items: list[dict]) -> list[dict]:
    """One full example plus one-liners: the generator's anchor for locators (design 12 §2)."""
    summary = []
    for index, item in enumerate(items):
        doc = item["doc"]
        block = {"id": doc["id"], "title": doc.get("title"), "driver": doc.get("driver"),
                 "ears": [criterion["ears"] for criterion in doc["expected"]]}
        if index == 0:
            block["example"] = {"steps": doc["steps"], "expected": doc["expected"]}
        summary.append(block)
    return summary


def scenario_hits(route: str, doc: dict) -> bool:
    """Coverage rule (declared before runs): a step or check addresses the changed route."""
    addresses = []
    for step in doc.get("steps") or []:
        addresses += [step.get("url"), step.get("path")]
    for criterion in doc.get("expected") or []:
        check = criterion.get("check") or {}
        addresses += [check.get("path")]
    for address in (item for item in addresses if item):
        path = str(address).split("{{base_url}}", 1)[-1].split("?", 1)[0].rstrip("/") or "/"
        if path == route or path.startswith(route + "/"):
            return True
    return False


def _base_gate_record(reports: list[dict] | None) -> dict:
    """Every criterion the clean-base run checked and dropped (design 12 §2)."""
    runs = reports or []
    return {
        "runs": [{"phase": item["phase"], "checked": item.get("checked") or [],
                  "dropped": item.get("dropped") or []} for item in runs],
        "checked": [entry for run in runs for entry in run.get("checked") or []],
        "dropped": [entry for run in runs for entry in run.get("dropped") or []],
        "rule": "same verify run on the unmodified tree before the freeze; a criterion that does "
                "not pass there is dropped, never re-valued (design 12 §2)",
    }


def cmd_generate(args) -> int:
    from varmistin import generator, repo_analysis
    from varmistin.config import resolve_settings
    from varmistin.llm_client import DEFAULT_MODEL, BudgetExceeded, LLMClient, LLMError
    from varmistin.scenario import discover_scenarios, load_scenario, read_approvals

    cfg = config()
    if cfg["model"] != DEFAULT_MODEL:
        raise SystemExit(
            f"variants.toml model {cfg['model']!r} != client default {DEFAULT_MODEL!r}")
    require_clean_tree()
    home = Path(args.home).expanduser()
    settings = resolve_settings(home=home, repo=ROOT)
    approvals = read_approvals(settings.approvals_path)
    saved = saved_summary([load_scenario(path, approvals, settings.spec)
                           for path in discover_scenarios(settings.scenarios_dir)])
    prompt_sha = "sha256:" + hashlib.sha256(
        (generator.SYSTEM + json.dumps(generator.output_schema(), sort_keys=True)).encode()
    ).hexdigest()

    index = {
        "schema": "varmistin.benchmark.freeze.v3",
        "generated_at": iso(),
        "model": cfg["model"],
        "temperature": cfg["temperature"],
        "prompt_version": generator.PROMPT_VERSION,
        "prompt_sha256": prompt_sha,
        "base_commit": git("rev-parse", "HEAD").stdout.strip(),
        "variants": {},
    }
    FROZEN.mkdir(parents=True, exist_ok=True)
    # Stage outside the repo tree: an untracked scenario file would enter the next variant's
    # `git ls-files -o` diff and poison its ChangeMap (and trip L6 with the word "valid").
    stage = WORK / "frozen"
    if stage.is_dir():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    for variant in variants():
        if args.only and variant["id"] not in args.only:
            continue
        slug = variant["id"]
        print(f"generate {slug}: {variant['patch']}")
        apply_patch(variant)
        try:
            change_map = repo_analysis.analyze(ROOT)
            client = LLMClient(home, f"bench-{slug}")
            try:
                result = generator.generate(change_map, settings.spec, saved, client,
                                            base_check=_base_checker(variant, home))
                generation_error = None
            except (LLMError, BudgetExceeded, RuntimeError) as exc:
                # A generation failure is a coverage miss with a reason, not a dropped patch.
                result = {"scenarios": [], "rejected": [], "calls": 0}
                generation_error = str(exc)[:300]
        finally:
            revert_patch(variant)
        out_dir = stage / slug
        out_dir.mkdir(parents=True, exist_ok=True)
        documents = []
        prefix = variant["id"].split("-", 1)[0]
        for doc in result["scenarios"]:
            frozen_doc = copy.deepcopy(doc)
            original = frozen_doc["id"]
            frozen_doc["id"] = f"{prefix}-{original}"
            if len(frozen_doc["id"]) > 63:
                raise SystemExit(f"scenario id too long: {frozen_doc['id']}")
            path = out_dir / f"{frozen_doc['id']}.yaml"
            path.write_text(yaml.safe_dump(frozen_doc, sort_keys=False, allow_unicode=True))
            documents.append({"id": frozen_doc["id"], "generated_id": original,
                              "path": (FROZEN / slug / path.name).relative_to(ROOT).as_posix(),
                              "sha256": sha256(path),
                              "hits_route": scenario_hits(variant["route"], frozen_doc)})
        index["variants"][slug] = {
            "patch": variant["patch"],
            "route": variant["route"],
            "family": variant["family"],
            "changed_files": [item["path"] for item in change_map.get("changed_files", [])],
            "facts": [item["path"] for item in generator.repo_facts(change_map)],
            "driver": change_map.get("driver"),
            "driver_reason": change_map.get("driver_reason"),
            "target_route": change_map.get("target_route"),
            "accepted": documents,
            "rejected": result.get("rejected", []),
            # Values the check round corrected, each with the quote it was derived from.
            "corrections": result.get("corrections", []),
            "unbacked": result.get("unbacked", []),
            "deduped": result.get("deduped", []),
            "base_gate": _base_gate_record(result.get("base")),
            "calls": result.get("calls", 0),
            "usage": client.usage.as_dict(),
            "error": generation_error,
            "coverage": any(item["hits_route"] for item in documents),
            "coverage_marked_by": "machine (run.py scenario_hits, declared before runs)",
        }
        print(f"  accepted {len(documents)} rejected {len(result.get('rejected', []))} "
              f"cost {client.usage.eur:.6f} EUR")

    if args.only:
        print("partial generation (--only): nothing published")
        return 0
    if FROZEN.is_dir():
        shutil.rmtree(FROZEN)
    shutil.move(str(stage), str(FROZEN))
    (FROZEN / "index.json").write_text(json.dumps(index, indent=2, ensure_ascii=False) + "\n")
    generate_json = {
        "schema": "varmistin.benchmark.generate.v3",
        "generated_at": index["generated_at"],
        "model": cfg["model"],
        "temperature": cfg["temperature"],
        "prompt_version": generator.PROMPT_VERSION,
        "prompt_sha256": prompt_sha,
        "base_gate_rule": "same verify run on the unmodified tree before the freeze",
        "total_cost_eur": round(sum(v["usage"]["eur"] for v in index["variants"].values()), 6),
        "variants": {slug: {key: value for key, value in item.items()
                            if key in ("patch", "route", "target_route", "driver", "accepted",
                                       "rejected", "corrections", "unbacked", "calls", "usage",
                                       "error", "coverage", "base_gate")}
                     for slug, item in index["variants"].items()},
    }
    (BENCH / "generate.json").write_text(json.dumps(generate_json, indent=2, ensure_ascii=False)
                                         + "\n")
    return 0


def _frozen_docs(slugs: list[str]) -> list[Path]:
    paths = []
    for slug in slugs:
        paths += sorted((FROZEN / slug).glob("*.yaml"))
    return paths


def _install_scenarios(paths: list[Path], home: Path) -> None:
    SCENARIOS.mkdir(parents=True, exist_ok=True)
    for stale in SCENARIOS.glob("*.yaml"):
        stale.unlink()
    for path in paths:
        (SCENARIOS / path.name).write_bytes(path.read_bytes())
    proc = subprocess.run([PY, "-m", "varmistin", "scenarios", "approve", "--repo", str(ROOT),
                           "--home", str(home)], capture_output=True, text=True)
    if proc.returncode != 0:
        raise SystemExit(f"scenario approval failed: {proc.stderr}")


def _restore_repo() -> None:
    """Restore the tracked tree and drop installed scenarios.

    An untracked scenario file left in the repo enters the next variant's ChangeMap and, in v2,
    the next round's Docker build context (it showed up as a second image digest).
    """
    for path in SCENARIOS.glob("*.yaml"):
        path.unlink()
    git("checkout", "--", ".varmistin")
    git("checkout", "--", "demo/shop/src")


def _base_checker(variant: dict, home: Path):
    """The base gate's runner: the same verify run on the unmodified tree (design 12 §2)."""
    count = [0]

    def check(docs: list[dict]) -> dict:
        count[0] += 1
        stage = WORK / "base" / variant["id"] / f"run{count[0]}"
        stage.mkdir(parents=True, exist_ok=True)
        paths = []
        for doc in docs:
            path = stage / f"{doc['id']}.yaml"
            path.write_text(yaml.safe_dump(doc, sort_keys=False, allow_unicode=True))
            paths.append(path)
        _install_scenarios(paths, home)
        revert_patch(variant)
        try:
            proc = subprocess.run([PY, "-m", "varmistin", "verify", "--json", "--repo", str(ROOT),
                                   "--home", str(home), "--trigger", "benchmark-base"],
                                  capture_output=True, text=True)
        finally:
            _restore_repo()
            apply_patch(variant)
        if not proc.stdout.strip():
            raise RuntimeError(f"base verification failed: {(proc.stderr or proc.stdout)[-400:]}")
        return json.loads(proc.stdout)

    return check


def cmd_run(args) -> int:
    index = json.loads((FROZEN / "index.json").read_text())
    for item in index["variants"].values():
        for document in item["accepted"]:
            path = ROOT / document["path"]
            if not path.is_file() or sha256(path) != document["sha256"]:
                raise SystemExit(f"frozen scenario changed after the freeze: {path}")
    require_clean_tree()
    WORK.mkdir(parents=True, exist_ok=True)
    runs = []
    for round_no in range(1, args.rounds + 1):
        home = WORK / f"round{round_no}" / "home"
        home.mkdir(parents=True, exist_ok=True)
        print(f"round {round_no}: env build")
        proc = subprocess.run([PY, "-m", "varmistin", "env", "build", "--repo", str(ROOT),
                               "--home", str(home), "--json"], capture_output=True, text=True)
        if proc.returncode != 0:
            raise SystemExit(f"env build failed: {proc.stderr[-800:]}")
        print(" ", proc.stdout.strip()[:200])

        baseline_scenarios = _frozen_docs(list(index["variants"]))
        runs.append(_verify("clean", "clean", None, baseline_scenarios, home, round_no))
        for variant in variants():
            slug = variant["id"]
            runs.append(_verify(slug, "bug", variant, _frozen_docs([slug]), home, round_no))
        print(f"round {round_no} done")
    _restore_repo()
    (BENCH / "runs.json").write_text(json.dumps({
        "schema": "varmistin.benchmark.runs.v1",
        "finished_at": iso(),
        "rounds": args.rounds,
        "freeze_generated_at": index["generated_at"],
        "model": index["model"],
        "platform": platform.platform(),
        "runs": runs,
    }, indent=2, ensure_ascii=False) + "\n")
    return 0


def _verify(slug: str, kind: str, variant: dict | None, scenarios: list[Path], home: Path,
            round_no: int) -> dict:
    print(f"  run {slug} ({kind}, {len(scenarios)} scenarios)")
    started = time.monotonic()
    try:
        _install_scenarios(scenarios, home)
        if variant:
            apply_patch(variant)
        proc = subprocess.run([PY, "-m", "varmistin", "verify", "--json", "--repo", str(ROOT),
                               "--home", str(home), "--trigger", "benchmark"],
                              capture_output=True, text=True)
        seconds = round(time.monotonic() - started, 1)
        result = json.loads(proc.stdout) if proc.stdout.strip() else None
    finally:
        _restore_repo()
    entry = {"round": round_no, "variant": slug, "kind": kind, "seconds": seconds,
             "process_exit": proc.returncode, "scenarios_requested": len(scenarios)}
    if result is None:
        entry.update({"outcome": None, "error": (proc.stderr or proc.stdout)[-800:]})
        return entry
    run_dir = home / "runs" / result["run_id"]
    manifest = {}
    if (run_dir / "manifest.json").is_file():
        manifest = json.loads((run_dir / "manifest.json").read_text())
    entry.update({
        "run_id": result["run_id"],
        "outcome": result["outcome"],
        "cost": result.get("cost"),
        "blocked": (manifest.get("blocked") or {}).get("reason"),
        "timings": manifest.get("timings"),
        "env": {"image_digest": (manifest.get("env") or {}).get("image_digest"),
                "network": (manifest.get("env") or {}).get("network")},
        "revision": result.get("revision"),
        "scenarios": [{"id": item["id"], "outcome": item["outcome"],
                       "flaky": item.get("flaky", False),
                       "criteria": [{"id": c["id"], "outcome": c["outcome"]}
                                    for c in item.get("criteria", [])]}
                      for item in result.get("scenarios", [])],
    })
    entry["generated_not_run"] = [s["id"] for s in entry["scenarios"]
                                  if s["outcome"] == "generated_not_run"]
    return entry


def _median(values: list[float]) -> float | None:
    return round(statistics.median(values), 1) if values else None


def cmd_report(args) -> int:
    runs = json.loads((BENCH / "runs.json").read_text())
    generate = json.loads((BENCH / "generate.json").read_text())
    index = json.loads((FROZEN / "index.json").read_text())
    bugs = [variant["id"] for variant in variants()]
    coverage = {slug: index["variants"][slug]["coverage"] for slug in bugs}
    entries = runs["runs"]
    by_round = {}
    for entry in entries:
        by_round.setdefault(entry["round"], []).append(entry)

    metrics = {
        "coverage": {"covered": sum(coverage.values()), "total": len(bugs),
                     "variants": coverage,
                     "rule": "machine: >=1 frozen scenario addresses the declared route "
                             "(scenario_hits, frozen before runs); an independent review "
                             "confirms the marking afterwards (design 15 §3)"},
        "detection": {},
        "false_pass": {},
        "false_bug": {},
        "flaky": {},
        "median_seconds": {},
        "cost_eur": {},
    }
    all_criteria = []
    all_scenarios = []
    for round_no, round_runs in sorted(by_round.items()):
        bug_runs = [item for item in round_runs if item["kind"] == "bug"]
        clean_runs = [item for item in round_runs if item["kind"] == "clean"]
        detected = [item["variant"] for item in bug_runs if item["outcome"] == "bugs"]
        false_passes = [item["variant"] for item in bug_runs if item["outcome"] == "passed"]
        false_bugs = [item["run_id"] for item in clean_runs if item["outcome"] == "bugs"]
        flaky = [scenario["id"] for item in round_runs for scenario in item["scenarios"]
                 if scenario.get("flaky")]
        metrics["detection"][str(round_no)] = {
            "detected": len(detected), "total": len(bug_runs), "variants": detected,
            "of_covered": f"{len(set(detected) & {s for s, c in coverage.items() if c})}"
                           f"/{sum(coverage.values())}",
        }
        metrics["false_pass"][str(round_no)] = {
            "passed": len(false_passes), "total": len(bug_runs), "variants": false_passes}
        metrics["false_bug"][str(round_no)] = {
            "bugs": len(false_bugs), "total": len(clean_runs), "runs": false_bugs}
        metrics["flaky"][str(round_no)] = {"flaky": len(flaky), "scenario_runs": sum(
            len(item["scenarios"]) for item in round_runs), "ids": flaky}
        metrics["median_seconds"][str(round_no)] = _median(
            [item["seconds"] for item in round_runs if item["seconds"]])
        metrics["cost_eur"][str(round_no)] = round(sum(
            (item.get("cost") or {}).get("eur", 0.0) for item in round_runs), 6)
        all_scenarios += [scenario for item in round_runs for scenario in item["scenarios"]]
        all_criteria += [criterion for item in round_runs for scenario in item["scenarios"]
                         for criterion in scenario["criteria"]]
    generation_cost = generate["total_cost_eur"]
    runs_cost = sum((item.get("cost") or {}).get("eur", 0.0) for item in entries)
    run_count = len([item for item in entries if item.get("run_id")])
    metrics["cost_eur"]["generation_total"] = generation_cost
    metrics["cost_eur"]["runs_total"] = round(runs_cost, 6)
    metrics["cost_eur"]["per_run"] = round((generation_cost + runs_cost) / run_count, 6) \
        if run_count else None
    metrics["median_seconds"]["all"] = _median([item["seconds"] for item in entries
                                                if item["seconds"]])
    metrics["tokens"] = {
        "generation_input": sum(v["usage"]["input_tokens"]
                                for v in generate["variants"].values()),
        "generation_output": sum(v["usage"]["output_tokens"]
                                 for v in generate["variants"].values()),
        "run_input": sum((item.get("cost") or {}).get("input_tokens", 0) for item in entries),
        "run_output": sum((item.get("cost") or {}).get("output_tokens", 0) for item in entries),
    }
    metrics["run_errors"] = [item["variant"] for item in entries if not item.get("run_id")]
    metrics["base_gate"] = {
        slug: {"checked": len(item["base_gate"]["checked"]),
               "dropped": item["base_gate"]["dropped"],
               "rule": item["base_gate"]["rule"]}
        for slug, item in index["variants"].items()}
    metrics["outcomes"] = {}
    for item in entries:
        key = f"{item['kind']}:{item.get('outcome')}"
        metrics["outcomes"][key] = metrics["outcomes"].get(key, 0) + 1

    result = {
        "schema": "varmistin.benchmark.v3",
        "finished_at": iso(),
        "model": generate["model"],
        "temperature": generate["temperature"],
        "prompt_version": generate["prompt_version"],
        "prompt_sha256": generate["prompt_sha256"],
        "platform": runs["platform"],
        "rounds": runs["rounds"],
        "coverage_rule": metrics["coverage"]["rule"],
        "metrics": metrics,
        "variants": index["variants"],
        "runs": entries,
    }
    (BENCH / "result.json").write_text(json.dumps(result, indent=2, ensure_ascii=False) + "\n")

    with (BENCH / "result.csv").open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["round", "variant", "kind", "outcome", "process_exit", "seconds",
                         "run_id", "scenarios", "generated_scenarios", "coverage",
                         "cost_eur", "input_tokens", "output_tokens", "blocked"])
        for item in entries:
            cost = item.get("cost") or {}
            writer.writerow([
                item["round"], item["variant"], item["kind"], item.get("outcome"),
                item.get("process_exit"), item["seconds"], item.get("run_id") or "",
                len(item.get("scenarios", [])), item["scenarios_requested"],
                coverage.get(item["variant"], ""), cost.get("eur", ""),
                cost.get("input_tokens", ""), cost.get("output_tokens", ""),
                (item.get("blocked") or "").replace("\n", " "),
            ])
    with (BENCH / "scenarios.csv").open("w", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["round", "variant", "scenario", "outcome", "flaky",
                         "criteria_passed", "criteria_bugs", "criteria_other"])
        for item in entries:
            for scenario in item.get("scenarios", []):
                outcomes = [criterion["outcome"] for criterion in scenario["criteria"]]
                writer.writerow([
                    item["round"], item["variant"], scenario["id"], scenario["outcome"],
                    scenario.get("flaky"),
                    outcomes.count("passed"), outcomes.count("bugs"),
                    len(outcomes) - outcomes.count("passed") - outcomes.count("bugs"),
                ])
    print(json.dumps(metrics, indent=2, ensure_ascii=False))
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="benchmark")
    sub = parser.add_subparsers(dest="command", required=True)
    generate = sub.add_parser("generate", help="generate and freeze scenarios per patch")
    generate.add_argument("--home", default="~/.varmistin")
    generate.add_argument("--only", nargs="*", help="variant ids (default: all)")
    generate.set_defaults(func=cmd_generate)
    run = sub.add_parser("run", help="run the frozen scenarios through varmistin verify")
    run.add_argument("--rounds", type=int, default=2)
    run.set_defaults(func=cmd_run)
    report = sub.add_parser("report", help="metrics, result.json and CSV from runs.json")
    report.set_defaults(func=cmd_report)
    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
