"""SQLite ledger: runs, run_scenarios, run_events and environments (design 11 §7)."""

from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY, repo TEXT, revision_sha TEXT, dirty_patch_sha TEXT,
  env_fingerprint TEXT, trigger TEXT, phase TEXT, outcome TEXT,
  created_at INTEGER, started_at INTEGER, finished_at INTEGER,
  cost_eur REAL, manifest_path TEXT
);
CREATE TABLE IF NOT EXISTS run_scenarios (
  run_id TEXT, scenario_id TEXT, scenario_hash TEXT, outcome TEXT,
  flaky INTEGER DEFAULT 0, evidence_dir TEXT, PRIMARY KEY (run_id, scenario_id)
);
CREATE TABLE IF NOT EXISTS run_events (
  run_id TEXT, kind TEXT, payload TEXT, created_at INTEGER
);
CREATE TABLE IF NOT EXISTS environments (
  repo TEXT, fingerprint TEXT, status TEXT, image_digest TEXT,
  built_at INTEGER, last_used_at INTEGER, PRIMARY KEY (repo, fingerprint)
);
CREATE TABLE IF NOT EXISTS handoffs (
  id TEXT PRIMARY KEY, run_id TEXT, scenario_id TEXT, target TEXT,
  ref TEXT, body_sha TEXT, created_at INTEGER, closed_at INTEGER
);
-- PR trigger state (design 14 §2): one active run per (repo, pr, head), plus the
-- comment ids already handled so an edited comment never starts a second run.
CREATE TABLE IF NOT EXISTS pr_runs (
  repo TEXT, pr INTEGER, head TEXT, run_id TEXT, comment_id TEXT,
  state TEXT, updated_at INTEGER, PRIMARY KEY (repo, pr, head)
);
CREATE TABLE IF NOT EXISTS pr_seen (
  repo TEXT, pr INTEGER, comment_id TEXT, created_at INTEGER,
  PRIMARY KEY (repo, pr, comment_id)
);
"""


class Ledger:
    def __init__(self, path):
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(path)
        self._db.row_factory = sqlite3.Row
        self._db.execute("PRAGMA journal_mode=WAL")
        self._db.executescript(_SCHEMA)

    def create_run(self, run_id, repo, revision, fingerprint, trigger="local") -> None:
        now = int(time.time())
        self._db.execute(
            "INSERT INTO runs (id, repo, revision_sha, dirty_patch_sha, env_fingerprint,"
            " trigger, phase, created_at, started_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                run_id,
                repo,
                revision.get("head"),
                revision.get("patch_sha256"),
                fingerprint,
                trigger,
                "queued",
                now,
                now,
            ),
        )
        self._db.commit()

    def phase(self, run_id, phase) -> None:
        self._db.execute("UPDATE runs SET phase=? WHERE id=?", (phase, run_id))
        self._db.commit()
        self.event(run_id, "phase", {"phase": phase})

    def scenario(self, run_id, scenario_id, scenario_hash, outcome, evidence_dir) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO run_scenarios"
            " (run_id, scenario_id, scenario_hash, outcome, flaky, evidence_dir)"
            " VALUES (?,?,?,?,0,?)",
            (run_id, scenario_id, scenario_hash, outcome, evidence_dir),
        )
        self._db.commit()

    def event(self, run_id, kind, payload) -> None:
        self._db.execute(
            "INSERT INTO run_events (run_id, kind, payload, created_at) VALUES (?,?,?,?)",
            (run_id, kind, json.dumps(payload, ensure_ascii=False), int(time.time())),
        )
        self._db.commit()

    def finish(self, run_id, outcome, manifest_path) -> None:
        self._db.execute(
            "UPDATE runs SET phase='done', outcome=?, finished_at=?, manifest_path=? WHERE id=?",
            (outcome, int(time.time()), str(manifest_path), run_id),
        )
        self._db.commit()

    def env_set(self, repo, fingerprint, status, image_digest) -> None:
        self._db.execute(
            "INSERT INTO environments (repo, fingerprint, status, image_digest, built_at,"
            " last_used_at) VALUES (?,?,?,?,?,?)"
            " ON CONFLICT(repo, fingerprint) DO UPDATE SET status=excluded.status,"
            " image_digest=excluded.image_digest, built_at=excluded.built_at",
            (repo, fingerprint, status, image_digest, int(time.time()), int(time.time())),
        )
        self._db.commit()

    def env_touch(self, repo, fingerprint) -> None:
        self._db.execute(
            "UPDATE environments SET last_used_at=? WHERE repo=? AND fingerprint=?",
            (int(time.time()), repo, fingerprint),
        )
        self._db.commit()

    def env_latest(self, repo) -> dict | None:
        row = self._db.execute(
            "SELECT repo, fingerprint, status, image_digest, built_at, last_used_at"
            " FROM environments WHERE repo=? ORDER BY built_at DESC LIMIT 1",
            (repo,),
        ).fetchone()
        return dict(row) if row else None

    def run(self, run_id) -> dict | None:
        row = self._db.execute("SELECT * FROM runs WHERE id=?", (run_id,)).fetchone()
        return dict(row) if row else None

    def runs(self, repo=None, outcome=None, limit=100, repos=None) -> list[dict]:
        query = "SELECT * FROM runs"
        clauses, params = [], []
        if repo:
            clauses.append("repo=?")
            params.append(repo)
        if repos:
            clauses.append(f"repo IN ({','.join('?' * len(repos))})")
            params.extend(repos)
        if outcome:
            clauses.append("outcome=?")
            params.append(outcome)
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY created_at DESC LIMIT ?"
        params.append(int(limit))
        return [dict(row) for row in self._db.execute(query, params).fetchall()]

    def scenario_rows(self, run_id) -> list[dict]:
        rows = self._db.execute(
            "SELECT * FROM run_scenarios WHERE run_id=? ORDER BY scenario_id", (run_id,)
        ).fetchall()
        return [dict(row) for row in rows]

    def events(self, run_id) -> list[dict]:
        rows = self._db.execute(
            "SELECT kind, payload, created_at FROM run_events WHERE run_id=? ORDER BY created_at",
            (run_id,),
        ).fetchall()
        return [dict(row) for row in rows]

    def previous_outcome(self, repo, run_id) -> str | None:
        row = self._db.execute(
            "SELECT outcome FROM runs WHERE repo=? AND id!=? AND outcome IS NOT NULL"
            " ORDER BY created_at DESC LIMIT 1",
            (repo, run_id),
        ).fetchone()
        return row["outcome"] if row else None

    def stop(self, run_id) -> bool:
        """`varmistin stop <run>`: an unfinished run becomes `superseded` (design 11 §8.13)."""
        cur = self._db.execute(
            "UPDATE runs SET phase='done', outcome='superseded', finished_at=?"
            " WHERE id=? AND outcome IS NULL",
            (int(time.time()), run_id),
        )
        self._db.commit()
        if cur.rowcount:
            self.event(run_id, "stop", {})
        return bool(cur.rowcount)

    def handoff(self, handoff_id, run_id, scenario_id, target, ref, body_sha) -> None:
        self._db.execute(
            "INSERT INTO handoffs (id, run_id, scenario_id, target, ref, body_sha, created_at)"
            " VALUES (?,?,?,?,?,?,?)",
            (handoff_id, run_id, scenario_id, target, ref, body_sha, int(time.time())),
        )
        self._db.commit()

    def handoffs(self, run_id=None, open_only=False) -> list[dict]:
        query = "SELECT * FROM handoffs"
        clauses, params = [], []
        if run_id:
            clauses.append("run_id=?")
            params.append(run_id)
        if open_only:
            clauses.append("closed_at IS NULL")
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        return [dict(row) for row in self._db.execute(query, params).fetchall()]

    def pr_run(self, repo, pr, head=None) -> dict | None:
        if head is None:
            row = self._db.execute(
                "SELECT * FROM pr_runs WHERE repo=? AND pr=? ORDER BY updated_at DESC LIMIT 1",
                (repo, pr),
            ).fetchone()
        else:
            row = self._db.execute(
                "SELECT * FROM pr_runs WHERE repo=? AND pr=? AND head=?", (repo, pr, head)
            ).fetchone()
        return dict(row) if row else None

    def pr_runs(self, repo) -> list[dict]:
        return [dict(row) for row in self._db.execute(
            "SELECT * FROM pr_runs WHERE repo=? ORDER BY updated_at DESC", (repo,)
        ).fetchall()]

    def pr_set(self, repo, pr, head, run_id, comment_id, state) -> None:
        self._db.execute(
            "INSERT INTO pr_runs (repo, pr, head, run_id, comment_id, state, updated_at)"
            " VALUES (?,?,?,?,?,?,?) ON CONFLICT(repo, pr, head) DO UPDATE SET"
            " run_id=excluded.run_id, comment_id=excluded.comment_id,"
            " state=excluded.state, updated_at=excluded.updated_at",
            (repo, pr, head, run_id, comment_id, state, int(time.time())),
        )
        self._db.commit()

    def pr_seen(self, repo, pr) -> set[str]:
        return {row["comment_id"] for row in self._db.execute(
            "SELECT comment_id FROM pr_seen WHERE repo=? AND pr=?", (repo, pr)
        ).fetchall()}

    def pr_mark(self, repo, pr, comment_id) -> None:
        self._db.execute(
            "INSERT OR IGNORE INTO pr_seen (repo, pr, comment_id, created_at) VALUES (?,?,?,?)",
            (repo, pr, comment_id, int(time.time())),
        )
        self._db.commit()

    def close(self) -> None:
        self._db.close()
