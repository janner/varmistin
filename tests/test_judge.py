"""Vision judge: evidence validation, mask/login policy, flake rules (design 12 §3-7)."""

import json
import os
import time

import pytest

from varmistin.judge import flake_verdict, judge_visual, validate_judgement
from varmistin.llm_client import BudgetExceeded

CRITERION = {
    "id": "E3",
    "ears": "WHEN the confirmation reloads THEN the discount SHALL remain visible",
    "check": {"kind": "visual", "rubric": "Order total still shows $80.00 after reload"},
}


class FakeClient:
    def __init__(self, content):
        self.content = content
        self.calls = []

    def complete(self, purpose, messages, **kwargs):
        self.calls.append(purpose)
        return {"content": self.content, "usage": {}, "model": "fake"}


class BrokenClient:
    def complete(self, purpose, messages, **kwargs):
        raise BudgetExceeded("per-run cost budget 1.5 EUR reached")


def make_shot(tmp_path, name="e3.png", age_s=0):
    path = tmp_path / "scenarios" / "s" / "screenshots" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"png")
    if age_s:
        stamp = time.time() - age_s
        os.utime(path, (stamp, stamp))
    return f"scenarios/s/screenshots/{name}"


def judgement(**overrides):
    data = {"criterion_id": "E3", "verdict": "passed", "observed": "$80.00 visible",
            "evidence": ["scenarios/s/screenshots/e3.png"], "reason": "clear"}
    data.update(overrides)
    return data


def test_passed_requires_an_existing_evidence_file(tmp_path):
    started = time.time() - 5
    clean, problems = validate_judgement(judgement(), "E3", tmp_path,
                                         ["scenarios/s/screenshots/e3.png"], started)
    assert clean is None and any("missing" in problem for problem in problems)

    make_shot(tmp_path)
    clean, problems = validate_judgement(judgement(), "E3", tmp_path,
                                         ["scenarios/s/screenshots/e3.png"], started)
    assert problems == []
    assert clean["verdict"] == "passed"


def test_passed_without_evidence_is_rejected(tmp_path):
    make_shot(tmp_path)
    clean, problems = validate_judgement(judgement(evidence=[]), "E3", tmp_path, [], time.time())
    assert clean is None
    assert any("passed without evidence" in problem for problem in problems)


def test_unknown_fields_and_wrong_criterion_id_are_rejected(tmp_path):
    make_shot(tmp_path)
    clean, problems = validate_judgement(judgement(confidence=0.9), "E3", tmp_path,
                                         ["scenarios/s/screenshots/e3.png"], 0)
    assert clean is None and any("unknown field" in problem for problem in problems)
    clean, problems = validate_judgement(judgement(criterion_id="E9"), "E3", tmp_path,
                                         ["scenarios/s/screenshots/e3.png"], 0)
    assert clean is None and any("criterion_id" in problem for problem in problems)


def test_evidence_predating_the_run_is_rejected(tmp_path):
    shot = make_shot(tmp_path, age_s=3600)
    clean, problems = validate_judgement(judgement(evidence=[shot]), "E3", tmp_path,
                                         [shot], time.time())
    assert clean is None and any("predates the run" in problem for problem in problems)


def test_judge_without_a_screenshot_stays_inconclusive(tmp_path):
    result = judge_visual(CRITERION, tmp_path / "scenarios" / "s", tmp_path,
                          FakeClient(judgement()), time.time(), [])
    assert result["outcome"] == "inconclusive"
    assert "no screenshot" in result["reason"]


def test_judge_without_a_client_stays_inconclusive(tmp_path):
    shot = make_shot(tmp_path)
    result = judge_visual(CRITERION, tmp_path / "scenarios" / "s", tmp_path, None,
                          time.time() - 5, [shot])
    assert result["outcome"] == "inconclusive"
    assert "unavailable" in result["reason"]
    assert (tmp_path / "scenarios" / "s" / "logs" / "e3-judge.json").is_file()


def test_judge_passed_with_a_missing_evidence_file_is_inconclusive(tmp_path):
    """EARS phase 2 #2: a `passed` without a real evidence file is rejected."""
    make_shot(tmp_path)
    client = FakeClient(judgement(evidence=["scenarios/s/screenshots/ghost.png"]))
    result = judge_visual(CRITERION, tmp_path / "scenarios" / "s", tmp_path, client,
                          time.time() - 5, ["scenarios/s/screenshots/e3.png"])
    assert result["outcome"] == "inconclusive"
    assert "rejected" in result["reason"]
    assert (tmp_path / "scenarios" / "s" / "logs" / "e3-judge.json").is_file()


def test_valid_judgement_fills_the_criterion(tmp_path):
    shot = make_shot(tmp_path)
    result = judge_visual(CRITERION, tmp_path / "scenarios" / "s", tmp_path,
                          FakeClient(judgement()), time.time() - 5, [shot])
    assert result["outcome"] == "passed"
    assert result["observed"] == "$80.00 visible"
    assert shot in result["evidence"]
    assert f"scenarios/s/logs/{CRITERION['id'].lower()}-judge.json" in result["evidence"]


def test_budget_exceeded_leaves_the_criterion_inconclusive(tmp_path):
    """EARS phase 2 #4: when the cost budget is hit, the remaining criteria are inconclusive."""
    shot = make_shot(tmp_path)
    result = judge_visual(CRITERION, tmp_path / "scenarios" / "s", tmp_path, BrokenClient(),
                          time.time() - 5, [shot])
    assert result["outcome"] == "inconclusive"
    assert "budget" in result["reason"]


@pytest.mark.parametrize("first, second, expected", [
    ("bugs", "bugs", ("bugs", False)),
    ("bugs", "passed", ("inconclusive", True)),
    ("bugs", None, ("bugs", False)),
    ("blocked", "blocked", ("blocked", False)),
    ("blocked", "passed", ("inconclusive", True)),
    ("passed", "bugs", ("passed", False)),
])
def test_flake_rules(first, second, expected):
    assert flake_verdict(first, second) == expected


def test_judge_output_is_written_as_evidence(tmp_path):
    shot = make_shot(tmp_path)
    judge_visual(CRITERION, tmp_path / "scenarios" / "s", tmp_path, FakeClient(judgement()),
                 time.time() - 5, [shot])
    log = json.loads((tmp_path / "scenarios" / "s" / "logs" / "e3-judge.json").read_text())
    assert log["problems"] == []
