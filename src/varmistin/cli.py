"""CLI: verify (with optional generation and judging), env build/test, scenarios, claims."""

from __future__ import annotations

import argparse
import json
import os
import platform
import secrets
import shutil
import sys
import time
import tomllib
from datetime import UTC, datetime
from pathlib import Path

import yaml

from . import (
    __version__,
    auth,
    clidrv,
    gc,
    generator,
    handoff,
    judge,
    mcp,
    notify,
    provisioner,
    repo_analysis,
    triggers,
)
from .config import ConfigError, resolve_settings
from .evidence import (
    evidence_row,
    finalize_criteria,
    unlisted_criterion_evidence,
    verify_evidence,
    write_json_atomic,
)
from .ledger import Ledger
from .llm_client import BudgetExceeded, LLMClient, LLMError, api_key, month_spend
from .outcome import OUTCOME_ENUM_VERSION, aggregate, exit_code
from .reporter import fix_prompt, write_fix_prompt
from .revision import git_revision
from .scenario import (
    check_supported,
    discover_scenarios,
    load_scenario,
    read_approvals,
    scenario_hash,
    secret_names,
    write_approvals,
)


def _iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _new_run_id() -> str:
    return datetime.now(UTC).strftime("r-%Y%m%d-%H%M%S-") + secrets.token_hex(2)


def _scenario_block(item: dict, proposed: bool, flaky: bool = False) -> dict:
    doc = item["doc"]
    return {
        "id": doc["id"],
        "version": doc["version"],
        "hash": item["hash"],
        "source": doc.get("source", {"type": "local"}),
        "saved": not proposed,
        "proposed": proposed,
        "flaky": flaky,
    }


def _criterion_block(criterion: dict) -> dict:
    block = {
        "id": criterion["id"],
        "outcome": criterion["outcome"],
        "evidence": criterion.get("evidence", []),
    }
    for key in ("observed", "reason", "error"):
        if criterion.get(key) is not None:
            block[key] = criterion[key]
    return block


def _saved_summary(scenarios: list[dict]) -> list[dict]:
    summary = []
    for index, item in enumerate(scenarios):
        block = {"id": item["doc"]["id"], "title": item["doc"]["title"],
                 "driver": item["doc"]["driver"],
                 "ears": [criterion["ears"] for criterion in item["doc"]["expected"]]}
        if index == 0:  # one full example anchors locators and format
            block["example"] = {"steps": item["doc"]["steps"],
                                "expected": item["doc"]["expected"]}
        summary.append(block)
    return summary


def _require_ready(ledger: Ledger, repo: str, fingerprint: str) -> None:
    row = ledger.env_latest(repo)
    if row is None:
        raise ConfigError("environment needs preparation: aja `varmistin env build`")
    if row["fingerprint"] != fingerprint:
        raise ConfigError(
            "environment needs preparation (fingerprint changed; lockfile, recipe or image): "
            "aja `varmistin env build`"
        )
    if row["status"] == "failed":
        raise ConfigError("environment build failed: aja `varmistin env build`")
    if row["status"] != "ready":
        raise ConfigError(f"environment state {row['status']}: aja `varmistin env build`")


def cmd_verify(args) -> int:
    settings = resolve_settings(home=args.home, repo=args.repo)
    # The KILL switch is checked before a run starts, not only per LLM call (design 10 §4).
    kill = settings.home / "KILL"
    if kill.is_file():
        raise ConfigError(f"kill switch present: {kill} (poista tiedosto kun ajot sallitaan)")
    spec = settings.spec
    if args.generate and spec.mode != "service" and not spec.ready_url:
        # cli/http work in mode: command; browser needs a ready URL.
        pass
    approvals = read_approvals(settings.approvals_path)
    paths = discover_scenarios(settings.scenarios_dir, args.scenario)
    if not paths and not args.generate:
        raise ConfigError(f"no scenarios in {settings.scenarios_dir}")
    scenarios = [load_scenario(path, approvals, spec) for path in paths]
    if args.generate and not api_key():
        raise ConfigError("--generate needs OPENROUTER_API_KEY (env or ~/.hermes/.env)")

    fingerprint = provisioner.fingerprint(spec, settings.repo)
    ledger = Ledger(settings.ledger_path)
    _require_ready(ledger, spec.repo, fingerprint)
    meta = provisioner.read_meta(settings, spec, fingerprint)
    if meta is None:
        raise ConfigError("environment needs preparation: aja `varmistin env build`")

    run_id = _new_run_id()
    run_dir = settings.runs_dir / run_id
    run_dir.mkdir(parents=True, exist_ok=False)
    revision = git_revision(settings.repo)
    started_at = _iso()
    phases: list[dict] = [
        {"name": "queued", "started_at": started_at, "finished_at": started_at}
    ]
    timings: dict[str, float] = {}
    ledger.create_run(run_id, spec.repo, revision, fingerprint, trigger=args.trigger)
    client = LLMClient(settings.home, run_id) if (
        args.generate or any(criterion["check"]["kind"] == "visual"
                             for item in scenarios for criterion in item["doc"]["expected"])
    ) else None
    secrets_values = provisioner.secret_values(settings, spec)

    def phase(canonical: str, timing_key: str, fn):
        ledger.phase(run_id, canonical)
        phase_started = _iso()
        t0 = time.monotonic()
        try:
            value = fn()
        except provisioner.ProvisionError as exc:
            phases.append(
                {"name": canonical, "started_at": phase_started, "finished_at": _iso(),
                 "error": str(exc)[:300]}
            )
            raise
        timings[timing_key] = round(time.monotonic() - t0, 3)
        phases.append(
            {"name": canonical, "started_at": phase_started, "finished_at": _iso()}
        )
        return value

    scenario_results: list[dict] = []
    evidence_rows: list[dict] = []
    documents: dict[str, dict] = {item["doc"]["id"]: item["doc"] for item in scenarios}
    runner_versions: dict = {}
    env = None
    selftest_result: dict = {}
    blocked: tuple[str, str] | None = None
    change_map: dict = {}
    proposed: list[dict] = []
    generation: dict = {"scenarios": [], "rejected": [], "calls": 0}
    generate_error: str | None = None
    proposed_ids: set[str] = set()

    def inspecting():
        nonlocal change_map
        change_map = repo_analysis.analyze(settings.repo)
        write_json_atomic(run_dir / "change-map.json", change_map)
        ledger.event(run_id, "phase", {"change_map": change_map["driver"],
                                       "material": change_map["material"]})

    def preparing():
        nonlocal env, selftest_result
        start = time.monotonic()
        env = provisioner.prepare(spec, settings, run_id, run_dir, meta)
        timings["start"] = round(time.monotonic() - start, 3)
        if spec.ready_url:
            timings["ready"] = provisioner.wait_ready(env, spec.ready_timeout_s)
        timings["fixtures"] = provisioner.fixtures(env)
        probe_start = time.monotonic()
        selftest_result = provisioner.selftest(env)
        timings["selftest"] = round(time.monotonic() - probe_start, 3)

    def copy_saved():
        for item in scenarios:
            scenario_dir = run_dir / "scenarios" / item["doc"]["id"]
            scenario_dir.mkdir(parents=True, exist_ok=True)
            scenario_dir.joinpath("scenario.yaml").write_bytes(item["path"].read_bytes())

    def generating():
        nonlocal proposed, generation, generate_error, proposed_ids
        copy_saved()
        if not args.generate:
            return
        try:
            generation = generator.generate(change_map, spec, _saved_summary(scenarios),
                                            client, args.instructions)
        except BudgetExceeded as exc:
            generate_error = f"cost budget stopped generation: {exc}"
        except LLMError as exc:
            generate_error = f"generation failed: {exc}"
        if generate_error:
            generation["error"] = generate_error
            ledger.event(run_id, "error", {"generation": generate_error})
            return
        paths_written = generator.write_proposed(run_dir, generation["scenarios"])
        proposed = [{"doc": doc, "hash": scenario_hash(path), "path": path}
                    for doc, path in zip(generation["scenarios"], paths_written, strict=True)]
        proposed_ids = {item["doc"]["id"] for item in proposed}
        for item in proposed:
            documents[item["doc"]["id"]] = item["doc"]
        ledger.event(run_id, "phase", {
            "generated": [doc["id"] for doc in generation["scenarios"]],
            "rejected": generation["rejected"],
        })

    def base_url() -> str:
        assert env is not None
        return provisioner.access_url(provisioner.origin(spec.ready_url), env) or ""

    def run_driver(doc: dict) -> dict:
        assert env is not None
        if doc["driver"] == "browser":
            if not base_url():
                raise provisioner.ProvisionError(
                    f"scenario {doc['id']} needs ready.url for the browser driver")
            wanted = {name: secrets_values[name] for name in secret_names(doc)
                      if name in secrets_values}
            return provisioner.run_scenario(env, doc, base_url(),
                                            provisioner.scenario_timeout(doc), wanted)
        if doc["driver"] == "http":
            if not base_url():
                raise provisioner.ProvisionError(
                    f"scenario {doc['id']} needs ready.url for the http driver")
            return provisioner.run_http(env, doc, base_url(), provisioner.scenario_timeout(doc))
        return clidrv.run_cli(doc, env, run_dir, base_url(), secrets_values)

    def judge_visuals(doc: dict, output: dict) -> None:
        visual_ids = {item["id"] for item in judge.visual_criteria(doc)}
        if not visual_ids:
            return
        started = judge.started_at_epoch(started_at)
        for index, criterion in enumerate(output["criteria"]):
            if criterion["id"] not in visual_ids:
                continue
            shots = judge.screenshot_evidence(criterion)
            judged = judge.judge_visual(
                next(item for item in doc["expected"] if item["id"] == criterion["id"]),
                run_dir / "scenarios" / doc["id"], run_dir, client, started, shots)
            output["criteria"][index] = judged
            for rel_path in judged["evidence"]:
                output["evidence"].append((doc["id"], judged["id"], rel_path))

    def attempt(item: dict) -> tuple[dict, str]:
        doc = item["doc"]
        output = run_driver(doc)
        finalize_criteria(output["criteria"], run_dir)
        judge_visuals(doc, output)
        outcome = aggregate([criterion["outcome"] for criterion in output["criteria"]])
        if doc["driver"] == "browser":
            scenario_dir = run_dir / "scenarios" / doc["id"]
            if not (scenario_dir / "video.webm").is_file() or not (
                    scenario_dir / "trace.zip").is_file():
                outcome = aggregate([outcome, "inconclusive"])
                ledger.event(run_id, "error",
                             {"reason": "browser evidence incomplete", "scenario": doc["id"]})
        return output, outcome

    def testing():
        nonlocal runner_versions
        assert env is not None
        for item in [*scenarios, *proposed]:
            doc = item["doc"]
            scenario_dir = run_dir / "scenarios" / doc["id"]
            (scenario_dir / "logs").mkdir(parents=True, exist_ok=True)
            try:
                output, outcome = attempt(item)
                attempts = [outcome]
                flaky = False
                if outcome in ("bugs", "blocked"):
                    second_output, second = attempt(item)
                    outcome, flaky = judge.flake_verdict(outcome, second)
                    attempts.append(second)
                    output = second_output if second else output
                    (scenario_dir / "logs" / "attempts.log").write_text(
                        "attempt outcomes: " + ", ".join(attempts) + "\n")
                    ledger.event(run_id, "error", {"scenario": doc["id"],
                                                   "attempts": attempts, "flaky": flaky})
            except provisioner.ProvisionError as exc:
                error = str(exc)[:300]
                (scenario_dir / "runner-error.log").write_text(error + "\n")
                ledger.event(run_id, "error", {"scenario": doc["id"], "runner": error})
                criteria = [{"id": c["id"], "outcome": "blocked", "error": error}
                            for c in doc["expected"]]
                scenario_results.append(
                    {"id": doc["id"], "hash": item["hash"], "outcome": "blocked",
                     "flaky": False, "proposed": doc["id"] in proposed_ids,
                     "criteria": criteria}
                )
                ledger.scenario(run_id, doc["id"], item["hash"], "blocked",
                                f"scenarios/{doc['id']}")
                continue
            runner_versions = output.get("tool_versions") or runner_versions
            scenario_results.append(
                {"id": doc["id"], "hash": item["hash"], "outcome": outcome, "flaky": flaky,
                 "proposed": doc["id"] in proposed_ids,
                 "criteria": [_criterion_block(c) for c in output["criteria"]]}
            )
            for entry in output["evidence"]:
                try:
                    evidence_rows.append(evidence_row(run_dir, *entry))
                except FileNotFoundError as exc:
                    ledger.event(run_id, "error", {"evidence": str(exc)})
            try:
                evidence_rows.append(evidence_row(
                    run_dir, doc["id"], None, f"scenarios/{doc['id']}/runner-result.json"))
            except FileNotFoundError:
                pass
            ledger.scenario(run_id, doc["id"], item["hash"], outcome, f"scenarios/{doc['id']}")

    try:
        phase("inspecting", "inspect", inspecting)
        try:
            phase("preparing", "prepare", preparing)
        except provisioner.ProvisionError as exc:
            blocked = ("blocked", str(exc))
        else:
            if env is not None and env.blockers:
                blocked = ("blockers", "; ".join(env.blockers))
            elif selftest_result.get("leaks"):
                leaks = ", ".join(p["probe"] for p in selftest_result["leaks"])
                blocked = ("blocked", f"selftest leak: {leaks}")
            if blocked:
                ledger.event(run_id, "error", {"reason": blocked[1]})

        total = scenarios + proposed
        if blocked:
            for item in total:
                scenario_dir = run_dir / "scenarios" / item["doc"]["id"]
                scenario_dir.mkdir(parents=True, exist_ok=True)
                scenario_dir.joinpath("scenario.yaml").write_bytes(item["path"].read_bytes())
                scenario_results.append(
                    {"id": item["doc"]["id"], "hash": item["hash"],
                     "outcome": "generated_not_run", "flaky": False,
                     "proposed": item["doc"]["id"] in proposed_ids, "criteria": []}
                )
        else:
            phase("generating", "generate", generating)
            # A budget/LLM stop only ends generation: saved scenarios still run, so the
            # outcome comes from their results (design 12 §4; `blocked` is for env crashes).
            if not scenarios and not proposed:
                ledger.event(run_id, "outcome", {
                    "outcome": "inconclusive" if generate_error else "skipped",
                    "reason": generate_error or generation.get("skipped")})
            else:
                phase("testing", "test", testing)

        def aggregate_phase():
            if blocked:
                outcome = blocked[0]
            elif generate_error and not scenario_results:
                outcome = "inconclusive"
            else:
                outcome = aggregate([s["outcome"] for s in scenario_results])
            prompt_text = fix_prompt(run_id, spec.repo, revision, spec, scenario_results,
                                     documents, secrets_values)
            prompt_path = write_fix_prompt(run_dir, prompt_text)
            manifest = _manifest(settings, spec, run_id, run_dir, revision, fingerprint, meta,
                                 phases, [*scenarios, *proposed], scenario_results,
                                 evidence_rows, runner_versions, started_at, outcome, timings,
                                 blocked, selftest_result, change_map, generation, client,
                                 env, proposed_ids)
            problems = verify_evidence(manifest, run_dir)
            problems += unlisted_criterion_evidence(scenario_results, evidence_rows)
            if problems:
                outcome = aggregate([outcome, "failed"])
                manifest["outcome"] = outcome
                ledger.event(run_id, "error", {"evidence_problems": problems})
            if prompt_path is not None:
                manifest["artifacts"] = {"fix_prompt": prompt_path.name}
            return manifest, outcome

        manifest, outcome = phase("aggregating", "aggregate", aggregate_phase)

        publishing_at = _iso()
        phases.append(
            {"name": "publishing", "started_at": publishing_at, "finished_at": publishing_at}
        )
        timings["publish"] = 0.0
        usage = client.usage.as_dict() if client else {
            "llm_calls": 0, "input_tokens": 0, "output_tokens": 0, "eur": 0.0}
        artifacts = {"manifest": "manifest.json", "change_map": "change-map.json"}
        if (run_dir / "fix-prompt.md").is_file():
            artifacts["fix_prompt"] = "fix-prompt.md"
        result = {
            "schema": "varmistin.result.v1",
            "run_id": run_id,
            "repo": spec.repo,
            "revision": revision,
            "environment_fingerprint": fingerprint,
            "outcome": outcome,
            "exit_code": exit_code(outcome),
            "started_at": started_at,
            "finished_at": _iso(),
            "scenarios": scenario_results,
            "artifacts": artifacts,
            "cost": usage,
        }
        ledger.phase(run_id, "publishing")
        write_json_atomic(run_dir / "manifest.json", manifest)
        write_json_atomic(run_dir / "result.json", result)
        ledger.finish(run_id, outcome, run_dir / "manifest.json")
        notify.budget_notice(settings.home, month_spend(settings.home / "audit.jsonl"))
        notify.maybe_notify(spec.repo, run_id, outcome,
                            ledger.previous_outcome(spec.repo, run_id))
    finally:
        if env is not None:
            provisioner.stop(env)
        ledger.close()

    if args.json_output:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        print(f"run {run_id}: {outcome} (exit {exit_code(outcome)})")
        if change_map:
            print(f"  change map: driver {change_map['driver']} "
                  f"({change_map['driver_reason']}), material {change_map['material']}")
        if generation.get("scenarios"):
            print(f"  generated: {[doc['id'] for doc in generation['scenarios']]}")
        if generation.get("rejected"):
            print(f"  rejected: {[item['id'] for item in generation['rejected']]}")
        if generation.get("error"):
            print(f"  generation: {generation['error'][:400]}")
        if blocked:
            print(f"  {blocked[0]}: {blocked[1][:400]}")
        for scenario in scenario_results:
            flag = " (flaky)" if scenario.get("flaky") else ""
            print(f"  scenario {scenario['id']}: {scenario['outcome']}{flag}")
            for criterion in scenario["criteria"]:
                print(f"    {criterion['id']} {criterion['outcome']} {criterion['evidence']}")
        print(f"  cost: {usage['llm_calls']} calls, {usage['input_tokens']}+"
              f"{usage['output_tokens']} tokens, {usage['eur']:.6f} EUR")
        print(f"  run dir: {run_dir}")
    return exit_code(outcome)


def _manifest(settings, spec, run_id, run_dir, revision, fingerprint, meta, phases,
              scenario_items, scenario_results, evidence_rows, runner_versions, started_at,
              outcome, timings, blocked, selftest_result, change_map, generation,
              client, env, proposed_ids) -> dict:
    flaky = {item["id"] for item in scenario_results if item.get("flaky")}
    return {
        "schema": "varmistin.manifest.v1",
        "run_id": run_id,
        "repo": spec.repo,
        "revision": revision,
        "environment_fingerprint": fingerprint,
        "environment_state": "ready",
        "env": {
            "kind": "docker",
            "mode": spec.mode,
            "machine": spec.machine,
            "image": meta["image"],
            "image_digest": meta.get("image_digest"),
            "base_image": spec.image,
            "network": getattr(env, "network_mode", None) or "internal",
            "ready_url": spec.ready_url,
            "setup_runs": 0,
            "build_setup_runs": meta.get("setup_runs", 0),
            "tmpfs": list(spec.tmpfs),
        },
        "phases": phases,
        "scenarios": [_scenario_block(item, item["doc"]["id"] in proposed_ids,
                                      item["doc"]["id"] in flaky) for item in scenario_items],
        "change_map": {
            "driver": change_map.get("driver"),
            "driver_reason": change_map.get("driver_reason"),
            "material": change_map.get("material"),
            "changed_files": [item["path"] for item in change_map.get("changed_files", [])],
        },
        "generation": {
            "accepted": [doc["id"] for doc in generation.get("scenarios", [])],
            "rejected": generation.get("rejected", []),
            "calls": generation.get("calls", 0),
            "skipped": generation.get("skipped"),
            "error": generation.get("error"),
        },
        "models": client.usage.models if client else [],
        "usage": client.usage.as_dict() if client else {
            "llm_calls": 0, "input_tokens": 0, "output_tokens": 0, "eur": 0.0},
        "started_at": started_at,
        "finished_at": _iso(),
        "outcome": outcome,
        "blocked": {"kind": blocked[0], "reason": blocked[1]} if blocked else None,
        "scenario_outcomes": [
            {"id": s["id"], "outcome": s["outcome"]} for s in scenario_results
        ],
        "evidence": evidence_rows,
        "selftest": selftest_result,
        "tool_versions": {
            "python": platform.python_version(),
            "playwright": runner_versions.get("playwright"),
            "chromium": runner_versions.get("chromium"),
            "docker": provisioner.docker_version(),
            "varmistin": __version__,
        },
        "timings": timings,
        "platform": platform.platform(),
    }


def _env_timings(settings, spec, run_dir) -> tuple[dict, dict, int]:
    """Build once, then start/ready/fixtures/selftest; returns timings, selftest, exit."""
    ledger = Ledger(settings.ledger_path)
    try:
        build_started = time.monotonic()
        built = provisioner.build(spec, settings, ledger)
        build_s = round(time.monotonic() - build_started, 3)
        env = provisioner.prepare(spec, settings, f"envtest-{secrets.token_hex(3)}",
                                  run_dir, built)
        try:
            timings = {"build": build_s, "build_cache_hit": built["cached"],
                       "build_setup_runs": built["setup_runs"], "setup_runs": 0}
            start = time.monotonic()
            if spec.ready_url:
                timings["ready"] = provisioner.wait_ready(env, spec.ready_timeout_s)
            timings["fixtures"] = provisioner.fixtures(env)
            if spec.mode == "command":
                proc = provisioner.exec_app(env, "pwd")
                if proc.returncode != 0:
                    raise provisioner.ProvisionError(
                        f"docker exec failed: {(proc.stderr or proc.stdout).strip()[-200:]}")
                timings["exec"] = round(time.monotonic() - start, 3)
            probe = provisioner.selftest(env)
            timings["selftest"] = round(time.monotonic() - start, 3)
            leaks = len(probe["leaks"])
            return timings, probe, 0 if not leaks else 3
        finally:
            provisioner.stop(env)
    finally:
        ledger.close()


def cmd_env_build(args) -> int:
    settings = resolve_settings(home=args.home, repo=args.repo)
    spec = settings.spec
    ledger = Ledger(settings.ledger_path)
    try:
        started = time.monotonic()
        meta = provisioner.build(spec, settings, ledger)
        seconds = round(time.monotonic() - started, 3)
    except provisioner.ProvisionError as exc:
        print(f"varmistin: {exc}", file=sys.stderr)
        return 5
    finally:
        ledger.close()
    state = "cache hit" if meta["cached"] else "built"
    if args.json_output:
        print(json.dumps({"state": state, "seconds": seconds,
                          "fingerprint": meta["fingerprint"], "image": meta["image"],
                          "image_digest": meta.get("image_digest"),
                          "setup_runs": meta["setup_runs"]}))
    else:
        print(f"env build: {state} in {seconds} s")
        print(f"  fingerprint: {meta['fingerprint']}")
        print(f"  image: {meta['image']} ({meta.get('image_digest')})")
        print(f"  setup commands run in this build: {meta['setup_runs']}")
    return 0


def cmd_env_test(args) -> int:
    settings = resolve_settings(home=args.home, repo=args.repo)
    spec = settings.spec
    run_root = settings.work_dir / f"envtest-{secrets.token_hex(3)}"
    run_dir = run_root / "out"
    run_dir.mkdir(parents=True)
    try:
        timings, probe, code = _env_timings(settings, spec, run_dir)
    except provisioner.ProvisionError as exc:
        print(f"BLOCKED: {exc}", file=sys.stderr)
        return 3
    finally:
        shutil.rmtree(run_root, ignore_errors=True)
    if args.json_output:
        print(json.dumps({"timings": timings, "selftest": probe, "result":
                          "READY" if code == 0 else "BLOCKED"}))
    else:
        for key in ("build", "ready", "fixtures", "exec", "selftest"):
            if key in timings:
                print(f"  {key}: {timings[key]} s")
        print(f"  build cache hit: {timings['build_cache_hit']}")
        print(f"  setup runs per run: {timings['setup_runs']}")
        print(f"  selftest: {len(probe['probes'])} probes, {len(probe['leaks'])} leaks")
        for leak in probe["leaks"]:
            print(f"    LEAK {leak['probe']}: {leak['detail']}")
        print("READY" if code == 0 else "BLOCKED")
    return code


def cmd_approve(args) -> int:
    repo = Path(args.repo).resolve()
    if args.run:
        return _approve_from_run(args, repo)
    scenarios_dir = repo / ".varmistin" / "scenarios"
    approvals_path = repo / ".varmistin" / "approved.json"
    settings = resolve_settings(home=args.home, repo=repo)
    paths = discover_scenarios(scenarios_dir, args.scenario)
    if not paths:
        raise ConfigError(f"no scenarios in {scenarios_dir}")
    approvals = read_approvals(approvals_path)
    for path in paths:
        try:
            doc = yaml.safe_load(path.read_bytes())
        except yaml.YAMLError as exc:
            raise ConfigError(f"{path}: invalid YAML: {exc}") from exc
        check_supported(doc, path, settings.spec)
        approvals[doc["id"]] = scenario_hash(path)
    write_approvals(approvals_path, approvals)
    print(f"approved {len(paths)} scenario(s) -> {approvals_path}")
    return 0


def _approve_from_run(args, repo: Path) -> int:
    written = generator.approve_proposed(
        args.run, repo, args.home, [*args.ids, *(args.scenario or [])])
    for path in written:
        print(f"approved {path.stem} -> {path}")
    return 0


def cmd_claims(args) -> int:
    repo = Path(args.repo).resolve()
    path = repo / "claims.toml"
    if not path.is_file():
        raise ConfigError(f"claims file missing: {path}")
    claims = tomllib.loads(path.read_text()).get("claims", {})
    scenario_files = sorted((repo / ".varmistin" / "scenarios").glob("*.yaml"))
    problems = []
    if claims.get("scenario_count") != len(scenario_files):
        problems.append(
            f"scenario_count {claims.get('scenario_count')} != {len(scenario_files)} files"
        )
    if claims.get("outcome_enum_version") != OUTCOME_ENUM_VERSION:
        problems.append(
            f"outcome_enum_version {claims.get('outcome_enum_version')} != {OUTCOME_ENUM_VERSION}"
        )
    if claims.get("scenario"):
        if not any(item.stem == claims["scenario"] for item in scenario_files):
            problems.append(f"scenario {claims['scenario']!r} does not exist")
    approvals = read_approvals(repo / ".varmistin" / "approved.json")
    for item in scenario_files:
        doc = yaml.safe_load(item.read_text())
        approved = approvals.get(doc.get("id"))
        if approved != scenario_hash(item):
            problems.append(f"{item.name}: not approved at its current hash")
    if problems:
        for problem in problems:
            print(f"claims: FAIL {problem}", file=sys.stderr)
        return 5
    print(
        f"claims: OK ({len(scenario_files)} scenario(s), outcome enum v{OUTCOME_ENUM_VERSION})"
    )
    return 0


def _home(args) -> Path:
    return Path(args.home or os.environ.get("VARMISTIN_HOME")
                or Path.home() / ".varmistin")


def cmd_serve(args) -> int:
    import uvicorn

    from .serve import create_app

    home = _home(args)
    if not auth.auth_path(home).is_file():
        value = auth.add_token(home, "local", "writer")
        print(f"created {auth.auth_path(home)}; local writer token: {value}")
    uvicorn.run(create_app(home), host=args.host, port=args.port, log_level=args.log_level)
    return 0


def cmd_mcp(args) -> int:
    return mcp.serve(_home(args))


def cmd_pr_poll(args) -> int:
    summary = triggers.poll(_home(args), only=args.repo, dry_run=args.dry_run)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


def cmd_stop(args) -> int:
    ledger = Ledger(_home(args) / "ledger.db")
    try:
        stopped = ledger.stop(args.run)
    finally:
        ledger.close()
    if not stopped:
        print(f"varmistin: run {args.run} not found or already finished", file=sys.stderr)
        return 5
    print(f"run {args.run}: superseded")
    return 0


def cmd_handoff(args) -> int:
    home = _home(args)
    settings = resolve_settings(home=args.home, repo=args.repo)
    config = settings.spec.raw.get("handoff") or {}
    out = handoff.handoff(
        home, args.run, args.scenario,
        board=args.board or config.get("kanban_board"),
        assignee=args.assignee or config.get("assignee") or "coder",
        kanban=args.kanban, print_only=args.print,
        auto_kanban=bool(config.get("auto_kanban")))
    print(out["body"] if args.print else (out["ref"] or out["path"]))
    return 0


def cmd_gc(args) -> int:
    summary = gc.gc(_home(args), run=args.run, repo=args.repo, all_media=args.all_media)
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


def cmd_evidence_verify(args) -> int:
    report, problems = gc.evidence_check(_home(args), args.run)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    for problem in problems:
        print(f"evidence: FAIL {problem}", file=sys.stderr)
    return 0 if not problems else 4


def cmd_token_add(args) -> int:
    value = auth.add_token(_home(args), args.name, args.role, args.repo)
    print(f"token {args.name} ({args.role}): {value}")
    print("tallenna token nyt; sitä ei näytetä uudelleen.")
    return 0


class _Parser(argparse.ArgumentParser):
    def error(self, message):  # usage error is the config/contract error, not "bugs"
        self.print_usage(sys.stderr)
        print(f"varmistin: {message}", file=sys.stderr)
        raise SystemExit(5)


def _parser() -> argparse.ArgumentParser:
    parser = _Parser(prog="varmistin")
    parser.add_argument("--version", action="version", version=f"varmistin {__version__}")
    sub = parser.add_subparsers(dest="command", required=True, parser_class=_Parser)

    verify = sub.add_parser("verify", help="run approved scenarios in the Docker sandbox")
    verify.add_argument("--json", dest="json_output", action="store_true")
    verify.add_argument("--scenario", action="append", help="scenario id or path (repeatable)")
    verify.add_argument("--generate", action="store_true",
                        help="generate proposed scenarios from the diff and run them too")
    verify.add_argument("--instructions", default=None,
                        help="free-form focus for the generator")
    verify.add_argument("--repo", default=".")
    verify.add_argument("--home", default=None)
    verify.add_argument("--trigger", default="local",
                        help="what started the run (local, pr, cron, mcp)")
    verify.set_defaults(func=cmd_verify)

    env = sub.add_parser("env", help="build and test the environment recipe")
    env_actions = env.add_subparsers(dest="action", required=True, parser_class=_Parser)
    for name, func, help_text in (
        ("build", cmd_env_build, "build the app image and /deps layer"),
        ("test", cmd_env_test, "build/start/ready/fixtures/selftest, print timings"),
    ):
        action = env_actions.add_parser(name, help=help_text)
        action.add_argument("--repo", default=".")
        action.add_argument("--home", default=None)
        action.add_argument("--json", dest="json_output", action="store_true")
        action.set_defaults(func=func)

    scenarios = sub.add_parser("scenarios", help="scenario library")
    actions = scenarios.add_subparsers(dest="action", required=True, parser_class=_Parser)
    approve = actions.add_parser("approve", help="approve scenarios at their current hash")
    approve.add_argument("run", nargs="?", help="run id: approve its proposed scenarios")
    approve.add_argument("ids", nargs="*", help="proposed scenario ids (default: all)")
    approve.add_argument("--repo", default=".")
    approve.add_argument("--home", default=None)
    approve.add_argument("--scenario", action="append")
    approve.set_defaults(func=cmd_approve)

    claims = sub.add_parser("claims", help="validate claims.toml")
    claims.add_argument("--repo", default=".")
    claims.set_defaults(func=cmd_claims)

    serve = sub.add_parser("serve", help="JSON-API on 127.0.0.1:8789 (token required)")
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8789)
    serve.add_argument("--log-level", default="warning")
    serve.add_argument("--home", default=None)
    serve.set_defaults(func=cmd_serve)

    mcp_server = sub.add_parser("mcp", help="MCP stdio server for coding agents")
    mcp_server.add_argument("--home", default=None)
    mcp_server.set_defaults(func=cmd_mcp)

    pr_poll = sub.add_parser("pr-poll", help="one PR poll round (Hermes cron calls this)")
    pr_poll.add_argument("--repo", default=None, help="repo name or github slug (default: all)")
    pr_poll.add_argument("--dry-run", action="store_true", help="read gh, mutate nothing")
    pr_poll.add_argument("--home", default=None)
    pr_poll.set_defaults(func=cmd_pr_poll)

    stop = sub.add_parser("stop", help="stop a run; it becomes superseded")
    stop.add_argument("run")
    stop.add_argument("--home", default=None)
    stop.set_defaults(func=cmd_stop)

    handoff_parser = sub.add_parser("handoff", help="repair package / kanban card for a run")
    handoff_parser.add_argument("run")
    handoff_parser.add_argument("--scenario", default=None)
    handoff_parser.add_argument("--kanban", action="store_true", help="create the kanban card")
    handoff_parser.add_argument("--board", default=None)
    handoff_parser.add_argument("--assignee", default=None)
    handoff_parser.add_argument("--print", action="store_true", help="print the card body only")
    handoff_parser.add_argument("--repo", default=".")
    handoff_parser.add_argument("--home", default=None)
    handoff_parser.set_defaults(func=cmd_handoff)

    gc_parser = sub.add_parser("gc", help="retention and media quota")
    gc_parser.add_argument("--run", default=None)
    gc_parser.add_argument("--repo", default=None, help="repo name filter (not a path)")
    gc_parser.add_argument("--all-media", dest="all_media", action="store_true")
    gc_parser.add_argument("--home", default=None)
    gc_parser.set_defaults(func=cmd_gc)

    evidence = sub.add_parser("evidence", help="evidence checks")
    evidence_actions = evidence.add_subparsers(dest="action", required=True, parser_class=_Parser)
    evidence_verify = evidence_actions.add_parser("verify", help="re-hash a run's evidence")
    evidence_verify.add_argument("run")
    evidence_verify.add_argument("--home", default=None)
    evidence_verify.set_defaults(func=cmd_evidence_verify)

    token = sub.add_parser("token", help="API tokens for `varmistin serve`")
    token_actions = token.add_subparsers(dest="action", required=True, parser_class=_Parser)
    token_add = token_actions.add_parser("add", help="create a reader/writer token")
    token_add.add_argument("--name", required=True)
    token_add.add_argument("--role", default="reader", choices=("reader", "writer"))
    token_add.add_argument("--repo", action="append", help="repo ACL (repeatable; default all)")
    token_add.add_argument("--home", default=None)
    token_add.set_defaults(func=cmd_token_add)
    return parser


def main(argv=None) -> int:
    args = _parser().parse_args(argv)
    try:
        return args.func(args)
    except ConfigError as exc:
        print(f"varmistin: {exc}", file=sys.stderr)
        return 5


if __name__ == "__main__":
    sys.exit(main())
