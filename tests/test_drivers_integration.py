"""Docker integration for the cli and http drivers (phase 2).

Run with VARMISTIN_DOCKER_TESTS=1. Uses the already-built `varmistin-runner:1` as base so
no external image is needed; the app container keeps the same sandbox flags as production.
"""

import json
import os
import shutil
import uuid
from pathlib import Path

import pytest
import yaml

from varmistin.cli import main

pytestmark = pytest.mark.skipif(
    not shutil.which("docker") or os.environ.get("VARMISTIN_DOCKER_TESTS") != "1",
    reason="docker integration tests need VARMISTIN_DOCKER_TESTS=1",
)
BASE = "varmistin-runner:1"


def make_repo(tmp_path: Path, recipe: dict, scenario: dict) -> tuple[Path, Path]:
    repo = tmp_path / f"repo-{uuid.uuid4().hex[:6]}"
    (repo / ".varmistin" / "scenarios").mkdir(parents=True)
    (repo / "data.txt").write_text("alpha\nbeta\n")
    (repo / ".varmistin.yaml").write_text(yaml.safe_dump(recipe))
    (repo / ".varmistin" / "scenarios" / f"{scenario['id']}.yaml").write_text(
        yaml.safe_dump(scenario, sort_keys=False))
    home = tmp_path / f"home-{uuid.uuid4().hex[:6]}"
    home.mkdir()
    assert main(["scenarios", "approve", "--repo", str(repo), "--home", str(home)]) == 0
    assert main(["env", "build", "--repo", str(repo), "--home", str(home)]) == 0
    return repo, home


def verify(repo: Path, home: Path) -> tuple[int, dict]:
    code = main(["verify", "--json", "--repo", str(repo), "--home", str(home)])
    run_dir = sorted((home / "runs").glob("r-*"))[-1]
    return code, json.loads((run_dir / "result.json").read_text())


def test_cli_driver_runs_a_command_and_checks_a_file(tmp_path):
    recipe = {
        "version": 1, "repo": "cli-drv",
        "environment": {"kind": "docker", "mode": "command", "machine": "S",
                        "image": BASE, "setup": [], "secrets": []},
    }
    scenario = {
        "version": 1, "id": "cli-data", "title": "CLI sees the repo",
        "goal": "A command runs inside the app container and the repo file is checkable",
        "driver": "cli",
        "steps": [
            {"action": "run", "argv": ["python", "-c", "print(open('data.txt').read())"],
             "cwd": "{{repo}}", "save_as": "read"},
            {"action": "run", "argv": ["python", "-c", "raise SystemExit(3)"],
             "cwd": "{{repo}}", "save_as": "fail"},
        ],
        "expected": [
            {"id": "E1", "ears": "WHEN the reader runs THEN it SHALL exit 0",
             "check": {"kind": "exit", "expected": 0, "step": 1}},
            {"id": "E2", "ears": "WHEN the failing command runs THEN it SHALL exit 3",
             "check": {"kind": "exit", "expected": 3, "step": 2}},
            {"id": "E3", "ears": "WHEN data.txt is read THEN it SHALL contain beta",
             "check": {"kind": "file", "path": "data.txt", "matcher": "contains",
                       "expected": "beta"}},
        ],
        "data_class": "test",
    }
    repo, home = make_repo(tmp_path, recipe, scenario)
    code, result = verify(repo, home)
    assert code == 0, result
    scenario_result = result["scenarios"][0]
    assert scenario_result["outcome"] == "passed"
    run_dir = home / "runs" / result["run_id"]
    assert (run_dir / "scenarios" / "cli-data" / "logs" / "read.log").is_file()
    assert (run_dir / "scenarios" / "cli-data" / "logs" / "e3-data.txt").is_file()


def test_http_driver_records_request_response_pairs(tmp_path):
    recipe = {
        "version": 1, "repo": "http-drv",
        "environment": {"kind": "docker", "mode": "service", "machine": "S",
                        "image": BASE, "setup": [],
                        "start": ["python", "-m", "http.server", "8000"],
                        "ready": {"url": "http://app:8000/", "timeout_s": 30},
                        "secrets": []},
    }
    scenario = {
        "version": 1, "id": "http-data", "title": "Static server answers",
        "goal": "The HTTP driver records a 200 for the index and a 404 for a missing path",
        "driver": "http",
        "steps": [
            {"action": "request", "method": "GET", "path": "/", "save_as": "index"},
        ],
        "expected": [
            {"id": "E1", "ears": "WHEN the index is fetched THEN it SHALL answer 200",
             "check": {"kind": "http", "step": 1, "status": 200}},
            {"id": "E2", "ears": "WHEN a missing path is fetched THEN it SHALL answer 404",
             "check": {"kind": "http", "method": "GET", "path": "/ghost.txt", "status": 404}},
        ],
        "data_class": "test",
    }
    repo, home = make_repo(tmp_path, recipe, scenario)
    code, result = verify(repo, home)
    assert code == 0, result
    run_dir = home / "runs" / result["run_id"]
    evidence = run_dir / "scenarios" / "http-data" / "http"
    assert (evidence / "index.json").is_file()
    assert (evidence / "e2.json").is_file()
    pair = json.loads((evidence / "index.json").read_text())
    assert pair["response"]["status"] == 200
    assert "get" in pair["request"]["method"].lower()
