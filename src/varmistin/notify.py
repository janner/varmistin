"""Matrix notification on a run state change (design 14 §5).

Only a new `bugs` or `blocked` is sent, never every run, and never secrets. The target
comes from `VARMISTIN_NOTIFY_TARGET` (e.g. `matrix`); unset means notifications are off.
A failed or missing `hermes` never changes a run's exit code.
"""

from __future__ import annotations

import os
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

_CHANGED = ("bugs", "blocked")
MONTHLY_CAP_EUR = 20.0
_WARN_SHARE = 0.8


def _send(target: str, text: str) -> str | None:
    try:
        proc = subprocess.run(["hermes", "send", "-t", target, "--subject", "Varmistin", text],
                              capture_output=True, text=True, check=False, timeout=30)
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"varmistin: notify failed: {type(exc).__name__}: {exc}", file=sys.stderr)
        return None
    if proc.returncode != 0:
        print(f"varmistin: notify failed: {(proc.stderr or proc.stdout).strip()[-200:]}",
              file=sys.stderr)
        return None
    return target


def maybe_notify(repo: str, run_id: str, outcome: str, previous: str | None) -> str | None:
    target = os.environ.get("VARMISTIN_NOTIFY_TARGET")
    if not target or outcome not in _CHANGED or outcome == previous:
        return None
    text = f"Varmistin: {repo} {run_id} -> {outcome} (edellinen: {previous or 'ei aiempaa'})"
    return _send(target, text)


def budget_notice(home, spend: float, limit: float = MONTHLY_CAP_EUR) -> str | None:
    """One notice per month when cloud spend crosses 80 % of the monthly cap (research 04)."""
    target = os.environ.get("VARMISTIN_NOTIFY_TARGET")
    marker = Path(home) / f"budget-warn-{datetime.now(UTC):%Y-%m}"
    if not target or spend < _WARN_SHARE * limit or marker.exists():
        return None
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.touch()
    return _send(target, f"Varmistin: kuukausibudjetti {spend:.2f}/{limit:.2f} EUR"
                         f" ({_WARN_SHARE:.0%} ylitetty)")
