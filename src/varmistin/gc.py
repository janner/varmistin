"""Retention, media quota and evidence re-verification (design 11 §9).

Manifest, result, fix-prompt and hashes stay forever; only media is evicted. Media of a
run with an open handoff is kept 90 days, otherwise 30, and the whole `runs/` tree is
capped at 10 GB by evicting the oldest media first.
"""

from __future__ import annotations

import json
import time
from pathlib import Path

from .config import ConfigError
from .evidence import verify_evidence
from .ledger import Ledger

KEEP = {"manifest.json", "result.json", "report.md", "fix-prompt.md", "change-map.json",
        "handoff.md", "scenario.yaml", "runner-result.json"}
RETENTION_DAYS = 30
HANDOFF_RETENTION_DAYS = 90
QUOTA_BYTES = 10 * 1024**3


def media_files(run_dir: Path) -> list[Path]:
    """Everything but the durable run files; `scenario.yaml` is the run's own record."""
    return [path for path in sorted(Path(run_dir).rglob("*"))
            if path.is_file() and path.name not in KEEP]


def _evict(paths, deleted: list[str], freed: list[int]) -> None:
    for path in paths:
        if not path.is_file():
            continue
        freed[0] += path.stat().st_size
        path.unlink()
        deleted.append(str(path))


def _record_eviction(db: Ledger, run_id: str, files: int, freed: int) -> None:
    """Design 11 §9: every eviction leaves a `gc` event in the ledger."""
    if files:
        db.event(run_id, "gc", {"deleted": files, "freed_bytes": freed})


def gc(home, run: str | None = None, repo: str | None = None, all_media: bool = False,
       now: float | None = None, quota_bytes: int = QUOTA_BYTES) -> dict:
    home, now = Path(home), now or time.time()
    db = Ledger(home / "ledger.db")
    deleted: list[str] = []
    freed = [0]
    try:
        if run:
            row = db.run(run)
            if row is None:
                raise ConfigError(f"run not found: {run}")
            rows = [row]
        else:
            rows = db.runs(repo=repo, limit=10000)
        open_handoffs = {item["run_id"] for item in db.handoffs(open_only=True)}

        for row in rows:
            run_dir = home / "runs" / row["id"]
            if not run_dir.is_dir():
                continue
            limit_days = (HANDOFF_RETENTION_DAYS if row["id"] in open_handoffs
                          else RETENTION_DAYS)
            if all_media:
                due = media_files(run_dir)
            else:
                due = [path for path in media_files(run_dir)
                       if (now - path.stat().st_mtime) / 86400 >= limit_days]
            before = (len(deleted), freed[0])
            _evict(due, deleted, freed)
            _record_eviction(db, row["id"], len(deleted) - before[0], freed[0] - before[1])

        total = 0
        sizes: list[tuple[float, Path]] = []
        if not run and (home / "runs").is_dir():
            for run_dir in (home / "runs").iterdir():
                if not run_dir.is_dir():
                    continue
                for path in media_files(run_dir):
                    size = path.stat().st_size
                    total += size
                    sizes.append((path.stat().st_mtime, path))
        if total > quota_bytes:
            for _, path in sorted(sizes):
                if total <= quota_bytes:
                    break
                before = freed[0]
                total -= path.stat().st_size
                _evict([path], deleted, freed)
                _record_eviction(db, path.relative_to(home / "runs").parts[0], 1,
                                 freed[0] - before)
    finally:
        db.close()

    return {"runs": len(rows), "deleted": len(deleted), "freed_bytes": freed[0],
            "media_bytes": max(total, 0), "files": deleted}


def evidence_check(home, run_id: str) -> tuple[dict, list[str]]:
    """Re-hash every evidence row in the manifest; a missing or changed file is a problem."""
    run_dir = Path(home) / "runs" / run_id
    manifest_path = run_dir / "manifest.json"
    if not manifest_path.is_file():
        raise ConfigError(f"run not found: {manifest_path}")
    manifest = json.loads(manifest_path.read_text())
    problems = verify_evidence(manifest, run_dir)
    return {"run_id": run_id, "evidence": len(manifest.get("evidence") or []),
            "problems": problems}, problems
