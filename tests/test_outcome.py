import itertools

import pytest

from varmistin.outcome import (
    EXIT_CODES,
    OUTCOME_ENUM_VERSION,
    OUTCOMES,
    aggregate,
    exit_code,
)

# Canonical priority: bugs > blocked > unsupported > blockers > failed > inconclusive > passed.
ORDER = ["bugs", "blocked", "unsupported", "blockers", "failed", "inconclusive", "passed"]


def test_outcome_enum_version_is_one():
    assert OUTCOME_ENUM_VERSION == 1


def test_priority_is_total_and_commutative_for_every_pair():
    for left, right in itertools.combinations(ORDER, 2):
        expected = left if ORDER.index(left) < ORDER.index(right) else right
        assert aggregate([left, right]) == expected
        assert aggregate([right, left]) == expected
    for single in ORDER:
        assert aggregate([single]) == single


def test_priority_group_boundaries():
    assert aggregate(["passed", "bugs"]) == "bugs"
    assert aggregate(["inconclusive", "passed"]) == "inconclusive"
    assert aggregate(["failed", "inconclusive"]) == "failed"
    assert aggregate([]) == "skipped"
    with pytest.raises(ValueError):
        aggregate(["passed", "skipped"])


def test_exit_codes_match_contract():
    expected = {
        "passed": 0,
        "bugs": 2,
        "blocked": 3,
        "unsupported": 3,
        "blockers": 3,
        "inconclusive": 4,
        "failed": 4,
        "skipped": 6,
        "generated_not_run": 6,
        "superseded": 7,
    }
    assert EXIT_CODES == expected
    for outcome, code in expected.items():
        assert exit_code(outcome) == code


def test_invariant_7_no_non_pass_outcome_exits_zero():
    for outcome in OUTCOMES:
        if outcome in ("passed", "in_progress"):
            continue
        assert exit_code(outcome) != 0


def test_invariant_11_in_progress_is_not_terminal():
    with pytest.raises(ValueError):
        exit_code("in_progress")


def test_unknown_outcome_is_rejected():
    with pytest.raises(ValueError):
        exit_code("done")
