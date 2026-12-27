"""Evidence hashing, manifest checks and the pass-requires-evidence rule (design 11 §8)."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

_KINDS = {".png": "screenshot", ".webm": "video", ".zip": "trace", ".log": "log",
          ".json": "http", ".csv": "file"}
_REDACT_PATTERNS = (
    re.compile(r"(?i)(bearer\s+)\S+"),
    re.compile(r"(?i)(basic\s+)[A-Za-z0-9+/=]{8,}"),
    re.compile(r"(?i)((?:password|passwd|token|secret|api[_-]?key)\s*[:=]\s*)\S+"),
    re.compile(r"(?i)(cookie:\s*)\S+"),
)


def redact(text: str, secrets: dict | None = None) -> str:
    """Strip known secret values (>= 8 chars) and credential-shaped substrings."""
    text = str(text)
    for name, value in (secrets or {}).items():
        if value and len(value) >= 8:
            text = text.replace(value, f"[REDACTED:{name}]")
    for pattern in _REDACT_PATTERNS:
        text = pattern.sub(lambda match: match.group(1) + "[REDACTED]", text)
    return text


def sha256_file(path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def write_json_atomic(path, data) -> None:
    path = Path(path)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    tmp.replace(path)


def evidence_row(run_dir, scenario_id: str, criterion_id: str | None, rel_path: str) -> dict:
    rel = Path(rel_path)
    if rel.is_absolute() or ".." in rel.parts:
        raise ValueError(f"evidence path must stay inside the run: {rel_path}")
    file_path = Path(run_dir) / rel
    if not file_path.is_file() or file_path.is_symlink():
        raise FileNotFoundError(f"evidence file missing or symlink: {rel_path}")
    return {
        "path": rel.as_posix(),
        "kind": _KINDS.get(rel.suffix, "other"),
        "sha256": sha256_file(file_path),
        "bytes": file_path.stat().st_size,
        "scenario_id": scenario_id,
        "criterion_id": criterion_id,
    }


def finalize_criteria(criteria: list[dict], run_dir) -> list[str]:
    """Demote any passed criterion that cannot point at an existing evidence file."""
    demoted = []
    for criterion in criteria:
        if criterion["outcome"] != "passed":
            continue
        paths = criterion.get("evidence") or []
        missing = []
        for rel_path in paths:
            file_path = Path(run_dir) / rel_path
            if Path(rel_path).is_absolute() or not file_path.is_file() or file_path.is_symlink():
                missing.append(rel_path)
        if not paths or missing:
            criterion["outcome"] = "inconclusive"
            criterion["reason"] = "passed without evidence" + (
                f": missing {missing}" if missing else ""
            )
            demoted.append(criterion["id"])
    return demoted


def verify_evidence(manifest: dict, run_dir) -> list[str]:
    """Every evidence path is relative, exists, is not a symlink and matches its sha256."""
    problems = []
    for row in manifest.get("evidence", []):
        rel = Path(row["path"])
        if rel.is_absolute() or ".." in rel.parts:
            problems.append(f"{row['path']}: not a relative path inside the run")
            continue
        file_path = Path(run_dir) / rel
        if file_path.is_symlink():
            problems.append(f"{row['path']}: symlink")
            continue
        if not file_path.is_file():
            problems.append(f"{row['path']}: missing")
            continue
        if sha256_file(file_path) != row["sha256"]:
            problems.append(f"{row['path']}: sha256 mismatch")
    return problems


def unlisted_criterion_evidence(scenario_results, evidence_rows) -> list[str]:
    """A criterion may only point at evidence the manifest actually hashed (phase-1 fix 7)."""
    known = {row["path"] for row in evidence_rows}
    problems = []
    for scenario in scenario_results:
        for criterion in scenario.get("criteria") or []:
            for rel_path in criterion.get("evidence") or []:
                if rel_path not in known:
                    problems.append(f"{scenario['id']}/{criterion['id']}: {rel_path}")
    return problems

