"""Handoff: card body carries repro/expected/observed/revision/evidence; kanban is opt-in."""

import json

import yaml

from varmistin.cli import main
from varmistin.config import ConfigError
from varmistin.handoff import card, handoff
from varmistin.ledger import Ledger

RESULT = {
    "schema": "varmistin.result.v1",
    "run_id": "r-20261223-120000-abcd",
    "repo": "demo-shop",
    "revision": {"head": "9f2c4a1", "dirty": False, "patch_sha256": None, "branch": "main"},
    "outcome": "bugs",
    "exit_code": 2,
    "scenarios": [
        {"id": "checkout-save20", "hash": "sha256:x", "outcome": "bugs", "flaky": False,
         "criteria": [
             {"id": "E1", "outcome": "passed",
              "evidence": ["scenarios/checkout-save20/screenshots/e1.png"]},
             {"id": "E2", "outcome": "bugs", "observed": "Simulated charge $100.00",
              "evidence": ["scenarios/checkout-save20/screenshots/e2.png"]}]},
        {"id": "signup", "hash": "sha256:y", "outcome": "passed", "flaky": False, "criteria": []},
    ],
}

FIX_PROMPT = """# Fix prompt: demo-shop (r-20261223-120000-abcd)

Revision: `9f2c4a1` branch `main`

Reproduce with the same run:

## Scenario `checkout-save20`: bugs

### E2 bugs

- Expected: WHEN checkout completes with SAVE20 THEN the recorded charge SHALL equal the total
- Observed: Simulated charge $100.00
"""

RECIPE = {
    "version": 1,
    "repo": "demo-shop",
    "handoff": {"kanban_board": "demo", "assignee": "coder", "auto_kanban": False},
    "environment": {"kind": "docker", "mode": "service", "machine": "S",
                    "image": "node:24-bookworm-slim", "setup": ["true"],
                    "start": ["npm", "run", "dev"], "ready": {"url": "http://app:4321/"}},
}


def make_run(tmp_path):
    home = tmp_path / "home"
    run_dir = home / "runs" / RESULT["run_id"]
    scenario_dir = run_dir / "scenarios" / "checkout-save20"
    (scenario_dir / "screenshots").mkdir(parents=True)
    for name in ("e1.png", "e2.png"):
        (scenario_dir / "screenshots" / name).write_bytes(b"png")
    (scenario_dir / "video.webm").write_bytes(b"webm")
    (run_dir / "result.json").write_text(json.dumps(RESULT))
    (run_dir / "fix-prompt.md").write_text(FIX_PROMPT)
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".varmistin.yaml").write_text(yaml.safe_dump(RECIPE))
    return home, repo, run_dir


def test_card_has_repro_context_and_evidence(tmp_path):
    home, _, run_dir = make_run(tmp_path)
    title, body = card(run_dir)
    assert title == "[Varmistin] checkout-save20 — bugs"
    assert "Observed: Simulated charge $100.00" in body
    assert "Expected: WHEN checkout completes with SAVE20" in body
    assert "revision: 9f2c4a1" in body and "run: r-20261223-120000-abcd" in body
    assert str(run_dir / "scenarios/checkout-save20/screenshots/e2.png") in body
    assert "varmistin verify --scenario checkout-save20 --json" in body


def test_card_requires_a_failing_scenario(tmp_path):
    home, _, run_dir = make_run(tmp_path)
    (run_dir / "result.json").write_text(json.dumps({**RESULT, "scenarios": []}))
    try:
        card(run_dir)
    except ConfigError as exc:
        assert "no failing scenario" in str(exc)
    else:  # pragma: no cover
        raise AssertionError("expected ConfigError")


def test_markdown_handoff_writes_a_file_and_ledger_row(tmp_path):
    home, _, run_dir = make_run(tmp_path)
    out = handoff(home, RESULT["run_id"])
    assert (run_dir / "handoff.md").is_file() and out["path"].endswith("handoff.md")
    db = Ledger(home / "ledger.db")
    rows = db.handoffs(RESULT["run_id"])
    db.close()
    assert len(rows) == 1 and rows[0]["target"] == "markdown"


def test_two_handoffs_in_the_same_second_do_not_collide(tmp_path):
    home, _, run_dir = make_run(tmp_path)
    handoff(home, RESULT["run_id"])
    handoff(home, RESULT["run_id"])  # same second and scenario: the id must still be unique
    db = Ledger(home / "ledger.db")
    try:
        rows = db.handoffs(RESULT["run_id"])
    finally:
        db.close()
    assert len(rows) == 2 and len({row["id"] for row in rows}) == 2


def test_kanban_handoff_is_opt_in_and_records_the_ref(tmp_path, monkeypatch):
    home, _, _ = make_run(tmp_path)
    calls = []
    monkeypatch.setattr("varmistin.handoff.create_kanban_card",
                        lambda title, body, board, assignee: calls.append((title, board, assignee))
                        or "t_abc123")
    out = handoff(home, RESULT["run_id"], kanban=True, board="demo")
    assert calls == [("[Varmistin] checkout-save20 — bugs", "demo", "coder")]
    assert out["ref"] == "t_abc123"
    db = Ledger(home / "ledger.db")
    assert db.handoffs(RESULT["run_id"])[0]["ref"] == "t_abc123"
    db.close()


def test_cli_print_does_not_write_a_handoff(tmp_path, capsys):
    home, repo, run_dir = make_run(tmp_path)
    code = main(["handoff", RESULT["run_id"], "--print", "--repo", str(repo),
                 "--home", str(home)])
    assert code == 0 and "## Context" in capsys.readouterr().out
    assert not (run_dir / "handoff.md").exists()
