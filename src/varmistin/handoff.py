"""Repair package and opt-in kanban card from a finished run (design 14 §4).

The fix-prompt is written by every run; a kanban card is a separate, explicit choice
(`handoff --kanban` or `.varmistin.yaml handoff.auto_kanban: true`).
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import subprocess
import time
from pathlib import Path

from .config import ConfigError
from .ledger import Ledger

_FAILING = ("bugs", "failed", "blocked", "blockers")


def _result(run_dir: Path) -> dict:
    path = Path(run_dir) / "result.json"
    if not path.is_file():
        raise ConfigError(f"run is not finished: {path} missing")
    return json.loads(path.read_text())


def _scenario(result: dict, scenario_id: str | None) -> dict:
    scenarios = result.get("scenarios") or []
    if scenario_id:
        match = next((item for item in scenarios if item["id"] == scenario_id), None)
        if match is None:
            raise ConfigError(f"scenario {scenario_id!r} is not in run {result['run_id']}")
        return match
    failing = [item for item in scenarios if item["outcome"] in _FAILING]
    if not failing:
        raise ConfigError(
            f"run {result['run_id']} has no failing scenario to hand off"
            f" (outcomes: {[item['outcome'] for item in scenarios]})"
        )
    return failing[0]


def _evidence_paths(run_dir: Path, scenario: dict) -> list[str]:
    paths = []
    for criterion in scenario.get("criteria") or []:
        paths.extend(criterion.get("evidence") or [])
    scenario_dir = Path(run_dir) / "scenarios" / scenario["id"]
    for name in ("video.webm", "trace.zip", "runner-result.json"):
        if (scenario_dir / name).is_file():
            paths.append(f"scenarios/{scenario['id']}/{name}")
    return list(dict.fromkeys(paths))


def card(run_dir: Path, scenario_id: str | None = None) -> tuple[str, str]:
    """Title and body for one failing scenario: fix-prompt + context + evidence."""
    run_dir = Path(run_dir)
    result = _result(run_dir)
    scenario = _scenario(result, scenario_id)
    title = f"[Varmistin] {scenario['id']} — {scenario['outcome']}"
    prompt_path = run_dir / "fix-prompt.md"
    prompt = prompt_path.read_text().strip() if prompt_path.is_file() else ""
    revision = result.get("revision") or {}
    parts = [prompt or f"# {title}", ""]
    parts += [
        "## Context",
        f"repo: {result['repo']} · revision: {revision.get('head')}"
        f" (dirty: {'yes' if revision.get('dirty') else 'no'})",
        f"run: {result['run_id']} · scenario: {scenario['id']}"
        f" · outcome: {scenario['outcome']}",
        "",
        "## Evidence",
    ]
    evidence = _evidence_paths(run_dir, scenario)
    parts += [f"{run_dir / path}" for path in evidence] or ["(no evidence files)"]
    parts += [
        "",
        "## Definition of done",
        f"Aja: `varmistin verify --scenario {scenario['id']} --json`",
        "Valmis kun skenaario on `passed` ja jokaisella kriteerillä on todiste.",
        "",
    ]
    return title, "\n".join(parts)


def create_kanban_card(title: str, body: str, board: str | None = None,
                       assignee: str = "coder") -> str:
    """Shell out to `hermes kanban create`; returns the task reference."""
    cmd = ["hermes", "kanban"]
    if board:
        cmd += ["--board", board]
    cmd += ["create", title, "--body-file", "-", "--assignee", assignee,
            "--priority", "70", "--json"]
    proc = subprocess.run(cmd, input=body, capture_output=True, text=True, check=False)
    if proc.returncode != 0:
        raise ConfigError(f"kanban create failed: {(proc.stderr or proc.stdout).strip()[-300:]}")
    ref = None
    try:
        payload = json.loads(proc.stdout)
        ref = payload.get("id") or payload.get("task_id") or payload.get("task", {}).get("id")
    except (json.JSONDecodeError, AttributeError):
        ref = None
    if not ref:
        match = re.search(r"\b(t_[0-9a-f]+)\b", proc.stdout)
        ref = match.group(1) if match else proc.stdout.strip().splitlines()[-1]
    return str(ref)


def handoff(home, run_id: str, scenario_id: str | None = None, board: str | None = None,
            assignee: str = "coder", kanban: bool = False, print_only: bool = False,
            auto_kanban: bool = False) -> dict:
    """Build the package; create the card only when asked (flag or opt-in config)."""
    home = Path(home)
    run_dir = home / "runs" / run_id
    if not run_dir.is_dir():
        raise ConfigError(f"run not found: {run_dir}")
    title, body = card(run_dir, scenario_id)
    result = _result(run_dir)
    scenario = _scenario(result, scenario_id)
    out = {"run_id": run_id, "scenario": scenario["id"], "title": title, "body": body,
           "ref": None, "path": None}
    if print_only:
        return out
    ledger = Ledger(home / "ledger.db")
    try:
        target = "kanban" if (kanban or auto_kanban) else "markdown"
        if target == "kanban":
            out["ref"] = create_kanban_card(title, body, board, assignee)
        else:
            path = run_dir / "handoff.md"
            path.write_text(body)
            out["path"] = str(path)
        ledger.handoff(
            f"h-{time.strftime('%Y%m%d-%H%M%S')}-{scenario['id'][:20]}-{secrets.token_hex(3)}",
            run_id, scenario["id"], target, out["ref"] or out["path"],
            "sha256:" + hashlib.sha256(body.encode()).hexdigest(),
        )
    finally:
        ledger.close()
    return out
