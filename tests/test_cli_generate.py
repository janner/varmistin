"""Phase 2 EARS through the CLI: generation, evidence invariants, flake and fix-prompt."""

import json
from pathlib import Path

import pytest
import yaml

from varmistin import provisioner, repo_analysis
from varmistin.cli import main
from varmistin.config import Settings
from varmistin.ledger import Ledger
from varmistin.llm_client import BudgetExceeded
from varmistin.scenario import load_scenario, read_approvals, scenario_hash

SCENARIO = {
    "version": 1,
    "id": "save20",
    "title": "Coupon",
    "goal": "Order total is discounted",
    "driver": "browser",
    "steps": [
        {"action": "goto", "url": "{{base_url}}/cart"},
        {"action": "click", "role": "button", "name": "Apply"},
        {"action": "reload"},
    ],
    "expected": [{"id": "E1", "ears": "WHEN coupon applied THEN total SHALL be $80.00",
                  "check": {"kind": "assertion", "role": "status", "name": "Order total",
                            "matcher": "have_text", "expected": "$80.00"}}],
    "data_class": "test",
}

PROPOSAL = {
    "version": 1,
    "id": "checkout-charge",
    "title": "Charge equals the discounted total",
    "goal": "The simulated charge after SAVE20 is the discounted total",
    "driver": "browser",
    "steps": [
        {"action": "goto", "url": "{{base_url}}/cart"},
        {"action": "fill", "label": "Coupon code", "value": "SAVE20"},
        {"action": "click", "role": "button", "name": "Apply"},
        {"action": "click", "role": "button", "name": "Complete checkout"},
        {"action": "reload"},
    ],
    "expected": [{"id": "E2", "ears": "WHEN checkout completes THEN the charge SHALL be $80.00",
                  "check": {"kind": "assertion", "role": "status",
                            "name": "Simulated charge", "matcher": "have_text",
                            "expected": "$80.00"}}],
    "data_class": "test",
}

RECIPE = {
    "version": 1,
    "repo": "demo",
    "environment": {
        "kind": "docker", "mode": "service", "machine": "S",
        "image": "node:24-bookworm-slim", "setup": ["true"],
        "start": ["npm", "run", "dev"],
        "ready": {"url": "http://app:4321/"},
        "secrets": [],
    },
}

CHANGE_MAP = {
    "repo": "demo",
    "revision": {"head": "abc123", "dirty": True, "patch_sha256": "sha256:x", "branch": "main"},
    "changed_files": [{"path": "src/scripts/shop.js", "status": "M", "symbols": ["initCart"]}],
    "symbols": ["initCart"],
    "routes": ["/cart"],
    "entrypoints": [],
    "tests": [],
    "docs": [],
    "graft": [],
    "driver": "browser",
    "driver_reason": "browser code changed",
    "material": True,
    "validation_change": False,
    "user_flows": ["visit /cart"],
    "diff": "- const charge_cents = total_cents;\n+ const charge_cents = subtotal;\n",
}


def make_repo(tmp_path: Path, doc: dict = SCENARIO) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    scenarios = repo / ".varmistin" / "scenarios"
    scenarios.mkdir(parents=True)
    path = scenarios / f"{doc['id']}.yaml"
    path.write_text(yaml.safe_dump(doc, sort_keys=False))
    (repo / ".varmistin.yaml").write_text(yaml.safe_dump(RECIPE))
    (repo / ".varmistin" / "approved.json").write_text(
        json.dumps({doc["id"]: scenario_hash(path)}))
    home = tmp_path / "home"
    home.mkdir()
    return repo, home


def mark_ready(tmp_path, monkeypatch, repo: Path, home: Path) -> None:
    monkeypatch.setattr(provisioner, "image_id", lambda image: None)
    spec = Settings(home=home, repo=repo, spec=_spec(repo)).spec
    fingerprint = provisioner.fingerprint(spec, repo)
    ledger = Ledger(home / "ledger.db")
    ledger.env_set(spec.repo, fingerprint, "ready", "sha256:image")
    ledger.close()
    meta = {"fingerprint": fingerprint, "image": "varmistin-app-demo:abc",
            "image_digest": "sha256:image", "base_image": "node:24-bookworm-slim",
            "machine": "S", "deps": [], "python_deps": False, "setup_runs": 1}
    path = provisioner.meta_path(Settings(home=home, repo=repo, spec=spec), spec, fingerprint)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(meta))


def _spec(repo: Path):
    from varmistin.envconfig import load_env_config

    return load_env_config(repo)


def stub_container(monkeypatch, spec, run_scenario):
    monkeypatch.setattr(provisioner, "prepare", lambda *a, **k: provisioner.Environment(
        spec=spec, run_id="r-test", image="varmistin-app-demo:abc", network=None,
        network_mode="internal", app="app", runner="runner"))
    monkeypatch.setattr(provisioner, "stop", lambda *a, **k: None)
    monkeypatch.setattr(provisioner, "wait_ready", lambda env, timeout: 0.0)
    monkeypatch.setattr(provisioner, "access_url", lambda url, env: url)
    monkeypatch.setattr(provisioner, "fixtures", lambda env: 0.0)
    monkeypatch.setattr(provisioner, "selftest", lambda env: {
        "probes": [{"probe": "x", "ok": True}], "leaks": [], "ok": True})
    monkeypatch.setattr(provisioner, "run_scenario", run_scenario)


def evidence_for(home: Path, doc: dict, criterion: dict, outcome: str,
                 observed: str | None = None) -> dict:
    run_dir = sorted((home / "runs").glob("r-*"))[-1]
    scenario_dir = run_dir / "scenarios" / doc["id"]
    (scenario_dir / "screenshots").mkdir(parents=True, exist_ok=True)
    shot = f"scenarios/{doc['id']}/screenshots/{criterion['id'].lower()}.png"
    (run_dir / shot).write_bytes(b"png")
    (scenario_dir / "video.webm").write_bytes(b"webm")
    (scenario_dir / "trace.zip").write_bytes(b"zip")
    (scenario_dir / "runner-result.json").write_text("{}")
    return {"id": criterion["id"], "outcome": outcome, "observed": observed,
            "evidence": [shot]}


def fake_generate(result):
    def generate(change_map, spec, saved, client, instructions=None):
        return result

    return generate


def test_ears_generation_runs_in_the_same_run_and_writes_fix_prompt(tmp_path, monkeypatch,
                                                                   capsys):
    repo, home = make_repo(tmp_path)
    mark_ready(tmp_path, monkeypatch, repo, home)
    spec = _spec(repo)
    monkeypatch.setattr(repo_analysis, "analyze", lambda r: CHANGE_MAP)
    monkeypatch.setattr("varmistin.cli.api_key", lambda: "test-key")
    monkeypatch.setattr("varmistin.cli.generator.generate", fake_generate({
        "scenarios": [PROPOSAL], "rejected": [], "calls": 1}))

    def run_scenario(env, doc, base_url, timeout, secrets=None):
        if doc["id"] == "checkout-charge":
            criteria = [evidence_for(home, doc, doc["expected"][0], "bugs", "$100.00")]
        else:
            criteria = [evidence_for(home, doc, doc["expected"][0], "passed", "$80.00")]
        return {"criteria": criteria, "evidence": [
            (doc["id"], c["id"], c["evidence"][0]) for c in criteria] + [
            (doc["id"], None, f"scenarios/{doc['id']}/video.webm"),
            (doc["id"], None, f"scenarios/{doc['id']}/trace.zip")],
            "steps_error": None,
            "tool_versions": {"playwright": "1.66.1", "chromium": "1260"}}

    stub_container(monkeypatch, spec, run_scenario)
    code = main(["verify", "--generate", "--json", "--repo", str(repo), "--home", str(home)])
    assert code == 2
    result = json.loads(capsys.readouterr().out)
    assert [s["id"] for s in result["scenarios"]] == ["save20", "checkout-charge"]
    proposed = next(s for s in result["scenarios"] if s["id"] == "checkout-charge")
    assert proposed["proposed"] is True and proposed["outcome"] == "bugs"
    run_dir = home / "runs" / result["run_id"]
    assert (run_dir / "change-map.json").is_file()
    assert (run_dir / "proposed-scenarios" / "checkout-charge.yaml").is_file()
    manifest = json.loads((run_dir / "manifest.json").read_text())
    assert manifest["generation"]["accepted"] == ["checkout-charge"]
    assert "fix_prompt" in manifest["artifacts"]
    prompt = (run_dir / "fix-prompt.md").read_text()
    assert "checkout-charge" in prompt and "$100.00" in prompt
    assert result["artifacts"]["fix_prompt"] == "fix-prompt.md"


def test_ears_passed_without_evidence_is_inconclusive(tmp_path, monkeypatch, capsys):
    repo, home = make_repo(tmp_path)
    mark_ready(tmp_path, monkeypatch, repo, home)

    def run_scenario(env, doc, base_url, timeout, secrets=None):
        run_dir = sorted((home / "runs").glob("r-*"))[-1]
        scenario_dir = run_dir / "scenarios" / doc["id"]
        scenario_dir.mkdir(parents=True, exist_ok=True)
        (scenario_dir / "video.webm").write_bytes(b"webm")
        (scenario_dir / "trace.zip").write_bytes(b"zip")
        return {"criteria": [{"id": "E1", "outcome": "passed", "observed": "$80.00",
                              "evidence": []}], "evidence": [], "steps_error": None,
                "tool_versions": {}}

    stub_container(monkeypatch, _spec(repo), run_scenario)
    code = main(["verify", "--json", "--repo", str(repo), "--home", str(home)])
    assert code == 4
    result = json.loads(capsys.readouterr().out)
    criterion = result["scenarios"][0]["criteria"][0]
    assert criterion["outcome"] == "inconclusive"
    assert "without evidence" in criterion["reason"]


def test_ears_failed_scenario_passing_rerun_is_inconclusive_and_flaky(tmp_path, monkeypatch,
                                                                     capsys):
    repo, home = make_repo(tmp_path)
    mark_ready(tmp_path, monkeypatch, repo, home)
    attempts = {"count": 0}

    def run_scenario(env, doc, base_url, timeout, secrets=None):
        attempts["count"] += 1
        if attempts["count"] == 1:
            criteria = [evidence_for(home, doc, doc["expected"][0], "bugs", "$100.00")]
        else:
            criteria = [evidence_for(home, doc, doc["expected"][0], "passed", "$80.00")]
        return {"criteria": criteria, "evidence": [
            (doc["id"], c["id"], c["evidence"][0]) for c in criteria] + [
            (doc["id"], None, f"scenarios/{doc['id']}/video.webm"),
            (doc["id"], None, f"scenarios/{doc['id']}/trace.zip")],
            "steps_error": None, "tool_versions": {}}

    stub_container(monkeypatch, _spec(repo), run_scenario)
    code = main(["verify", "--json", "--repo", str(repo), "--home", str(home)])
    assert code == 4
    result = json.loads(capsys.readouterr().out)
    assert attempts["count"] == 2
    scenario = result["scenarios"][0]
    assert (scenario["outcome"], scenario["flaky"]) == ("inconclusive", True)
    run_dir = home / "runs" / result["run_id"]
    manifest = json.loads((run_dir / "manifest.json").read_text())
    assert manifest["scenarios"][0]["flaky"] is True
    assert (run_dir / "scenarios" / "save20" / "logs" / "attempts.log").is_file()


def test_verify_without_generate_never_calls_the_llm(tmp_path, monkeypatch, capsys):
    repo, home = make_repo(tmp_path)
    mark_ready(tmp_path, monkeypatch, repo, home)
    monkeypatch.setattr("varmistin.cli.generator.generate",
                        lambda *a, **k: pytest.fail("generator must not run"))

    def run_scenario(env, doc, base_url, timeout, secrets=None):
        criteria = [evidence_for(home, doc, doc["expected"][0], "passed", "$80.00")]
        return {"criteria": criteria, "evidence": [
            (doc["id"], c["id"], c["evidence"][0]) for c in criteria] + [
            (doc["id"], None, f"scenarios/{doc['id']}/video.webm"),
            (doc["id"], None, f"scenarios/{doc['id']}/trace.zip")],
            "steps_error": None, "tool_versions": {}}

    stub_container(monkeypatch, _spec(repo), run_scenario)
    code = main(["verify", "--json", "--repo", str(repo), "--home", str(home)])
    assert code == 0
    assert json.loads(capsys.readouterr().out)["cost"]["llm_calls"] == 0


def test_visual_criterion_is_judged_even_without_generate(tmp_path, monkeypatch, capsys):
    scenario = json.loads(json.dumps(SCENARIO))
    scenario["id"] = "visual22"
    scenario["expected"].append({
        "id": "E2",
        "ears": "WHEN the coupon is applied THEN the totals area SHALL show $80.00",
        "check": {"kind": "visual", "rubric": "Order total $80.00 and Discount -$20.00",
                  "timeout_ms": 5000},
    })
    repo, home = make_repo(tmp_path, scenario)
    mark_ready(tmp_path, monkeypatch, repo, home)

    def run_scenario(env, doc, base_url, timeout, secrets=None):
        criteria = [evidence_for(home, doc, doc["expected"][0], "passed", "$80.00")]
        visual = evidence_for(home, doc, doc["expected"][1], "inconclusive")
        criteria.append(visual)
        return {"criteria": criteria, "evidence": [
            (doc["id"], c["id"], c["evidence"][0]) for c in criteria] + [
            (doc["id"], None, f"scenarios/{doc['id']}/video.webm"),
            (doc["id"], None, f"scenarios/{doc['id']}/trace.zip")],
            "steps_error": None, "tool_versions": {}}

    calls = []

    class FakeUsage:
        models = {}

        def as_dict(self):
            return {"llm_calls": 1, "input_tokens": 800, "output_tokens": 100, "eur": 0.00003}

    class FakeLLM:
        usage = FakeUsage()

        def __init__(self, *args, **kwargs):
            pass

        def complete(self, purpose, messages, **kwargs):
            calls.append(purpose)
            return {"content": {"criterion_id": "E2", "verdict": "passed",
                                "observed": "$80.00 and -$20.00 visible",
                                "evidence": ["scenarios/visual22/screenshots/e2.png"],
                                "reason": "clear"}, "usage": {}, "model": "fake"}

    monkeypatch.setattr("varmistin.cli.LLMClient", FakeLLM)
    stub_container(monkeypatch, _spec(repo), run_scenario)
    code = main(["verify", "--json", "--repo", str(repo), "--home", str(home)])
    assert code == 0
    result = json.loads(capsys.readouterr().out)
    criterion = next(c for c in result["scenarios"][0]["criteria"] if c["id"] == "E2")
    assert criterion["outcome"] == "passed"
    assert calls == ["judge_visual"]
    assert result["cost"]["llm_calls"] == 1


def test_scenarios_approve_copies_a_proposed_scenario_into_the_library(tmp_path):
    repo, home = make_repo(tmp_path)
    run_dir = home / "runs" / "r-20260101-000000-aaaa"
    (run_dir / "proposed-scenarios").mkdir(parents=True)
    (run_dir / "proposed-scenarios" / "checkout-charge.yaml").write_text(
        yaml.safe_dump(PROPOSAL, sort_keys=False))
    assert main(["scenarios", "approve", "r-20260101-000000-aaaa", "checkout-charge",
                 "--repo", str(repo), "--home", str(home)]) == 0
    target = repo / ".varmistin" / "scenarios" / "checkout-charge.yaml"
    assert target.is_file()
    approvals = read_approvals(repo / ".varmistin" / "approved.json")
    assert approvals["checkout-charge"] == scenario_hash(target)
    assert load_scenario(target, approvals)["doc"]["id"] == "checkout-charge"


def test_scenarios_approve_rejects_a_broken_proposal(tmp_path):
    repo, home = make_repo(tmp_path)
    run_dir = home / "runs" / "r-20260101-000000-bbbb"
    (run_dir / "proposed-scenarios").mkdir(parents=True)
    broken = json.loads(json.dumps(PROPOSAL))
    broken["steps"] = [{"action": "goto", "url": "https://example.com/"}]
    (run_dir / "proposed-scenarios" / "checkout-charge.yaml").write_text(
        yaml.safe_dump(broken, sort_keys=False))
    assert main(["scenarios", "approve", "r-20260101-000000-bbbb", "checkout-charge",
                 "--repo", str(repo), "--home", str(home)]) == 5
    assert not (repo / ".varmistin" / "scenarios" / "checkout-charge.yaml").exists()


def test_budget_stop_during_generation_still_runs_the_saved_scenarios(tmp_path, monkeypatch,
                                                                     capsys):
    """EARS 4: a generation stop must not cancel the saved, non-LLM scenarios."""
    repo, home = make_repo(tmp_path)
    mark_ready(tmp_path, monkeypatch, repo, home)
    monkeypatch.setattr(repo_analysis, "analyze", lambda r: CHANGE_MAP)
    monkeypatch.setattr("varmistin.cli.api_key", lambda: "test-key")

    def budget_stopped(*args, **kwargs):
        raise BudgetExceeded("per-run cost budget 1.5 EUR reached")

    monkeypatch.setattr("varmistin.cli.generator.generate", budget_stopped)

    def run_scenario(env, doc, base_url, timeout, secrets=None):
        criteria = [evidence_for(home, doc, doc["expected"][0], "passed", "$80.00")]
        return {"criteria": criteria, "evidence": [
            (doc["id"], c["id"], c["evidence"][0]) for c in criteria] + [
            (doc["id"], None, f"scenarios/{doc['id']}/video.webm"),
            (doc["id"], None, f"scenarios/{doc['id']}/trace.zip")],
            "steps_error": None, "tool_versions": {}}

    stub_container(monkeypatch, _spec(repo), run_scenario)
    code = main(["verify", "--generate", "--json", "--repo", str(repo), "--home", str(home)])
    assert code == 0
    result = json.loads(capsys.readouterr().out)
    assert [s["id"] for s in result["scenarios"]] == ["save20"]
    assert result["scenarios"][0]["outcome"] == "passed"
    manifest = json.loads((home / "runs" / result["run_id"] / "manifest.json").read_text())
    assert manifest["blocked"] is None
    assert manifest["generation"]["accepted"] == []
    assert "cost budget stopped generation" in manifest["generation"]["error"]


def test_scenarios_approve_accepts_a_proposal_with_a_declared_secret(tmp_path):
    recipe = json.loads(json.dumps(RECIPE))
    recipe["environment"]["secrets"] = ["TEST_LOGIN"]
    repo, home = make_repo(tmp_path)
    (repo / ".varmistin.yaml").write_text(yaml.safe_dump(recipe))
    proposal = json.loads(json.dumps(PROPOSAL))
    proposal["steps"][1] = {"action": "fill", "label": "Password",
                            "value": "{{secret:TEST_LOGIN}}"}
    proposal["mask_selectors"] = ["#password"]
    run_dir = home / "runs" / "r-20260101-000000-cccc"
    (run_dir / "proposed-scenarios").mkdir(parents=True)
    (run_dir / "proposed-scenarios" / "checkout-charge.yaml").write_text(
        yaml.safe_dump(proposal, sort_keys=False))
    assert main(["scenarios", "approve", "r-20260101-000000-cccc", "checkout-charge",
                 "--repo", str(repo), "--home", str(home)]) == 0
    target = repo / ".varmistin" / "scenarios" / "checkout-charge.yaml"
    assert "{{secret:TEST_LOGIN}}" in target.read_text()
