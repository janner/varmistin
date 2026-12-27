"""Outcome taxonomy, aggregation priority and exit codes (design 11 §3-4)."""

OUTCOME_ENUM_VERSION = 1

OUTCOMES = (
    "passed",
    "bugs",
    "blocked",
    "unsupported",
    "blockers",
    "failed",
    "inconclusive",
    "skipped",
    "superseded",
    "generated_not_run",
    "in_progress",
)

CRITERION_OUTCOMES = ("passed", "bugs", "blocked", "blockers", "unsupported", "inconclusive")

EXIT_CODES = {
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

# Lower rank wins: bugs > blocked > unsupported > blockers > failed > inconclusive > passed.
_RANK = {
    "bugs": 0,
    "blocked": 1,
    "unsupported": 2,
    "blockers": 3,
    "failed": 4,
    "inconclusive": 5,
    "passed": 6,
}


def exit_code(outcome: str) -> int:
    if outcome == "in_progress":
        raise ValueError("in_progress is not terminal and has no exit code")
    if outcome not in EXIT_CODES:
        raise ValueError(f"unknown outcome: {outcome!r}")
    return EXIT_CODES[outcome]


def aggregate(outcomes) -> str:
    """Worst outcome by the canonical priority; no test verdicts -> skipped."""
    items = list(outcomes)
    if not items:
        return "skipped"
    unknown = [o for o in items if o not in _RANK]
    if unknown:
        raise ValueError(f"outcome cannot be aggregated: {unknown!r}")
    return min(items, key=_RANK.__getitem__)


def is_pass(outcome: str) -> bool:
    return outcome == "passed"
