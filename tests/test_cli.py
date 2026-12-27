import json
from pathlib import Path

import pytest
import yaml

from varmistin import provisioner
from varmistin.cli import main
from varmistin.config import Settings
from varmistin.ledger import Ledger
from varmistin.scenario import scenario_hash

SCENARIO = {
    "version": 1,
    "id": "save20",
    "title": "Coupon",
    "goal": "Order total is discounted",
    "driver": "browser",
    "steps": [
        {"action": "goto", "url": "{{base_url}}/"},
        {"action": "click", "role": "button", "name": "Apply"},
        {"action": "reload"},
    ],
    "expected": [
        {
            "id": "E1",
            "ears": "WHEN coupon applied THEN total SHALL be $80.00",
            "check": {
                "kind": "assertion",
                "role": "status",
                "name": "Order total",
                "matcher": "have_text",
                "expected": "$80.00",
            },
        }
    ],
    "data_class": "test",
}

RECIPE = {
    "version": 1,
    "repo": "demo",
    "environment": {
        "kind": "docker",
        "mode": "service",
        "machine": "S",
        "image": "node:24-bookworm-slim",
        "setup": ["true"],
        "start": ["npm", "run", "dev"],
        "ready": {"url": "http://app:4321/"},
        "secrets": [],
    },
}


def make_repo(tmp_path: Path, approved: bool = True) -> tuple[Path, Path]:
    repo = tmp_path / "repo"
    scenarios = repo / ".varmistin" / "scenarios"
    scenarios.mkdir(parents=True)
    scenario = scenarios / f"{SCENARIO['id']}.yaml"
    scenario.write_text(yaml.safe_dump(SCENARIO))
    (repo / ".varmistin.yaml").write_text(yaml.safe_dump(RECIPE))
    approvals = {"save20": scenario_hash(scenario)} if approved else {}
    (repo / ".varmistin" / "approved.json").write_text(json.dumps(approvals))
    home = tmp_path / "home"
    home.mkdir()
    return repo, home


def mark_ready(tmp_path, monkeypatch, repo: Path, home: Path, status: str = "ready") -> str:
    monkeypatch.setattr(provisioner, "image_id", lambda image: None)
    settings = Settings(home=home, repo=repo, spec=_spec(repo))
    fingerprint = provisioner.fingerprint(settings.spec, repo)
    ledger = Ledger(home / "ledger.db")
    ledger.env_set(settings.spec.repo, fingerprint, status, "sha256:image")
    ledger.close()
    meta = {
        "fingerprint": fingerprint,
        "image": "varmistin-app-demo:abc",
        "image_digest": "sha256:image",
        "base_image": "node:24-bookworm-slim",
        "machine": "S",
        "deps": [],
        "python_deps": False,
        "setup_runs": 1,
    }
    path = provisioner.meta_path(settings, settings.spec, fingerprint)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(meta))
    return fingerprint


def _spec(repo: Path):
    from varmistin.envconfig import load_env_config

    return load_env_config(repo)


def fake_environment(spec) -> provisioner.Environment:
    return provisioner.Environment(
        spec=spec, run_id="r-test", image="varmistin-app-demo:abc", network=None,
        network_mode="internal", app="app", runner="runner",
    )


def stub_container_calls(monkeypatch, spec, selftest=None):
    monkeypatch.setattr(provisioner, "prepare", lambda *a, **k: fake_environment(spec))
    monkeypatch.setattr(provisioner, "stop", lambda *a, **k: None)
    monkeypatch.setattr(provisioner, "wait_ready", lambda env, timeout: 0.0)
    monkeypatch.setattr(provisioner, "access_url", lambda url, env: url)
    monkeypatch.setattr(provisioner, "fixtures", lambda env: 0.0)
    monkeypatch.setattr(
        provisioner, "selftest",
        lambda env: selftest or {"probes": [{"probe": "x", "ok": True}], "leaks": [],
                                 "ok": True},
    )


def test_usage_errors_return_5():
    with pytest.raises(SystemExit) as exc:
        main(["frobnicate"])
    assert exc.value.code == 5
    with pytest.raises(SystemExit) as exc:
        main(["verify", "--dev-local"])
    assert exc.value.code == 5


def test_verify_without_recipe_is_config_error(tmp_path):
    assert main(["verify", "--repo", str(tmp_path), "--home", str(tmp_path / "home")]) == 5


def test_claims_accepts_repo_claims():
    assert main(["claims", "--repo", str(Path(__file__).resolve().parents[1])]) == 0


def test_unapproved_scenario_returns_5_without_running(tmp_path):
    repo, home = make_repo(tmp_path, approved=False)
    assert main(["verify", "--repo", str(repo), "--home", str(home)]) == 5


def test_the_kill_switch_stops_verify_before_anything_runs(tmp_path, monkeypatch):
    repo, home = make_repo(tmp_path)
    mark_ready(tmp_path, monkeypatch, repo, home)
    monkeypatch.setattr(provisioner, "prepare", lambda *a, **k: pytest.fail("must not run"))
    (home / "KILL").write_text("")
    assert main(["verify", "--repo", str(repo), "--home", str(home)]) == 5
    assert list((home / "runs").glob("*")) == []


def test_unbuilt_environment_returns_5_and_does_not_run(tmp_path, monkeypatch):
    repo, home = make_repo(tmp_path)
    monkeypatch.setattr(provisioner, "image_id", lambda image: None)
    monkeypatch.setattr(provisioner, "prepare", lambda *a, **k: pytest.fail("must not run"))
    assert main(["verify", "--repo", str(repo), "--home", str(home)]) == 5
    runs = list((home / "runs").glob("*")) if (home / "runs").is_dir() else []
    assert runs == []


def test_lockfile_change_makes_environment_need_preparation(tmp_path, monkeypatch):
    repo, home = make_repo(tmp_path)
    (repo / "package-lock.json").write_text('{"lockfileVersion": 3}')
    mark_ready(tmp_path, monkeypatch, repo, home)
    monkeypatch.setattr(provisioner, "prepare", lambda *a, **k: pytest.fail("must not run"))
    (repo / "package-lock.json").write_text('{"lockfileVersion": 3, "changed": true}')
    assert main(["verify", "--repo", str(repo), "--home", str(home)]) == 5


def test_failed_environment_returns_5(tmp_path, monkeypatch):
    repo, home = make_repo(tmp_path)
    mark_ready(tmp_path, monkeypatch, repo, home, status="failed")
    monkeypatch.setattr(provisioner, "prepare", lambda *a, **k: pytest.fail("must not run"))
    assert main(["verify", "--repo", str(repo), "--home", str(home)]) == 5


def test_selftest_leak_blocks_the_run(tmp_path, monkeypatch, capsys):
    repo, home = make_repo(tmp_path)
    mark_ready(tmp_path, monkeypatch, repo, home)
    spec = _spec(repo)
    leak = [{"probe": "connect-192.0.2.1:443", "ok": False, "detail": "connected"}]
    stub_container_calls(monkeypatch, spec,
                         selftest={"probes": leak, "leaks": leak, "ok": False})
    code = main(["verify", "--json", "--repo", str(repo), "--home", str(home)])
    assert code == 3
    result = json.loads(capsys.readouterr().out)
    assert result["outcome"] == "blocked"
    assert result["scenarios"][0]["outcome"] == "generated_not_run"
    run_dir = home / "runs" / result["run_id"]
    manifest = json.loads((run_dir / "manifest.json").read_text())
    assert "selftest leak" in manifest["blocked"]["reason"]
    assert manifest["scenario_outcomes"] == [
        {"id": "save20", "outcome": "generated_not_run"}
    ]


def test_runner_crash_blocks_instead_of_exiting_1(tmp_path, monkeypatch, capsys):
    repo, home = make_repo(tmp_path)
    mark_ready(tmp_path, monkeypatch, repo, home)
    stub_container_calls(monkeypatch, _spec(repo))
    monkeypatch.setattr(
        provisioner, "run_scenario",
        lambda *a, **k: (_ for _ in ()).throw(
            provisioner.ProvisionError("browser did not launch")),
    )
    code = main(["verify", "--json", "--repo", str(repo), "--home", str(home)])
    assert code == 3
    result = json.loads(capsys.readouterr().out)
    assert result["outcome"] == "blocked"
    assert result["scenarios"][0]["outcome"] == "blocked"
    assert result["scenarios"][0]["criteria"][0]["outcome"] == "blocked"
    run_dir = home / "runs" / result["run_id"]
    assert (run_dir / "result.json").is_file()
    assert (run_dir / "scenarios" / "save20" / "runner-error.log").is_file()
    ledger = Ledger(home / "ledger.db")
    row = ledger._db.execute("SELECT phase, outcome FROM runs").fetchone()
    ledger.close()
    assert (row["phase"], row["outcome"]) == ("done", "blocked")


def test_passed_run_collects_evidence_and_setup_runs_zero(tmp_path, monkeypatch, capsys):
    repo, home = make_repo(tmp_path)
    mark_ready(tmp_path, monkeypatch, repo, home)
    stub_container_calls(monkeypatch, _spec(repo))

    def fake_run(env, doc, base_url, timeout, secrets=None):
        assert base_url == "http://app:4321"
        run_dir = sorted((home / "runs").glob("r-*"))[-1]
        scenario_dir = run_dir / "scenarios" / doc["id"]
        (scenario_dir / "screenshots").mkdir(parents=True, exist_ok=True)
        (scenario_dir / "screenshots" / "e1.png").write_bytes(b"png")
        (scenario_dir / "video.webm").write_bytes(b"webm")
        (scenario_dir / "trace.zip").write_bytes(b"zip")
        (scenario_dir / "runner-result.json").write_text("{}")
        return {
            "criteria": [{"id": "E1", "outcome": "passed", "observed": "$80.00",
                          "evidence": [f"scenarios/{doc['id']}/screenshots/e1.png"]}],
            "evidence": [(doc["id"], "E1", f"scenarios/{doc['id']}/screenshots/e1.png"),
                         (doc["id"], None, f"scenarios/{doc['id']}/video.webm"),
                         (doc["id"], None, f"scenarios/{doc['id']}/trace.zip")],
            "steps_error": None,
            "tool_versions": {"playwright": "1.66.1", "chromium": "1248"},
        }

    monkeypatch.setattr(provisioner, "run_scenario", fake_run)
    code = main(["verify", "--json", "--repo", str(repo), "--home", str(home)])
    assert code == 0
    result = json.loads(capsys.readouterr().out)
    assert result["outcome"] == "passed"
    run_dir = home / "runs" / result["run_id"]
    manifest = json.loads((run_dir / "manifest.json").read_text())
    assert manifest["env"]["setup_runs"] == 0
    assert manifest["env"]["build_setup_runs"] == 1
    assert manifest["selftest"]["ok"] is True
    assert {row["path"] for row in manifest["evidence"]} >= {
        "scenarios/save20/screenshots/e1.png",
        "scenarios/save20/video.webm",
        "scenarios/save20/trace.zip",
        "scenarios/save20/runner-result.json",
    }
