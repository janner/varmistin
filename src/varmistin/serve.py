"""JSON-API for runs, evidence and handoffs (design 14 §6).

The UI is phase 4; this is the API it will use. Every endpoint needs a bearer token
from `~/.varmistin/auth.yaml`: missing/unknown -> 401, missing scope or repo ACL -> 403.
"""

from __future__ import annotations

import json
from pathlib import Path

import yaml
from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse, PlainTextResponse
from pydantic import BaseModel

from . import generator, handoff
from .auth import AuthError, Token, authenticate, authorize, load_tokens
from .config import ConfigError, repo_config
from .ledger import Ledger

_STATIC = Path(__file__).resolve().parent / "static"


class HandoffRequest(BaseModel):
    scenario: str | None = None
    kanban: bool = True
    assignee: str = "coder"


class ApproveRequest(BaseModel):
    ids: list[str] = []


def _run_dir(home: Path, run_id: str) -> Path:
    return home / "runs" / run_id


def _inside(root: Path, rel: str) -> Path:
    """Resolve `rel` under `root`; no traversal, no absolute paths, no symlinks."""
    path = Path(rel)
    if path.is_absolute() or ".." in path.parts:
        raise HTTPException(400, "path must be relative and inside the run")
    raw = root / path
    target = raw.resolve()
    if raw.is_symlink() or not target.is_relative_to(root.resolve()):
        raise HTTPException(400, "path escapes the run")
    return target


def create_app(home) -> FastAPI:
    home = Path(home)
    app = FastAPI(title="varmistin", version="0.2.0")

    def token_for(scope: str):
        def dependency(authorization: str | None = Header(default=None)) -> Token:
            try:  # re-read per request: `varmistin token add` needs no restart
                token = authenticate(load_tokens(home), authorization)
                authorize(token, scope)
            except AuthError as exc:
                headers = {"WWW-Authenticate": "Bearer"} if exc.status == 401 else None
                raise HTTPException(exc.status, exc.detail, headers=headers) from exc
            return token
        return dependency

    def ledger() -> Ledger:
        return Ledger(home / "ledger.db")

    def run_row(db: Ledger, run_id: str) -> dict:
        row = db.run(run_id)
        if row is None:
            raise HTTPException(404, f"run not found: {run_id}")
        return row

    def check_repo(token: Token, repo: str) -> None:
        if token.repos and repo not in token.repos:
            raise HTTPException(403, f"token {token.name!r} has no access to repo {repo!r}")

    def read_artifact(run_id: str, name: str) -> dict | None:
        path = _run_dir(home, run_id) / name
        return json.loads(path.read_text()) if path.is_file() else None

    @app.get("/health")
    def health():
        return {"ok": True}

    # The UI is static files; data still needs a token (design 14 §6), so the shell itself
    # carries nothing secret.
    @app.get("/", include_in_schema=False)
    @app.get("/runs/{run_id}", include_in_schema=False)
    def ui(run_id: str | None = None):
        return FileResponse(_STATIC / "index.html")

    @app.get("/static/{name}", include_in_schema=False)
    def static_file(name: str):
        target = _STATIC / name
        if "/" in name or not target.is_file():
            raise HTTPException(404, "not found")
        return FileResponse(target)

    @app.get("/api/runs")
    def list_runs(repo: str | None = None, outcome: str | None = None,
                  token: Token = Depends(token_for("run:read"))):
        db = ledger()
        try:
            # ACL in SQL: filtering after LIMIT hid allowed runs behind newer ones.
            rows = db.runs(repo=repo, outcome=outcome, repos=list(token.repos) or None)
        finally:
            db.close()
        return {"runs": [row for row in rows if token.allows("run:read", row["repo"])]}

    @app.get("/api/runs/{run_id}")
    def get_run(run_id: str, token: Token = Depends(token_for("run:read"))):
        db = ledger()
        try:
            row = run_row(db, run_id)
            scenarios = db.scenario_rows(run_id)
            events = db.events(run_id)
        finally:
            db.close()
        check_repo(token, row["repo"])
        return {"run": row, "scenarios": scenarios, "events": events,
                "manifest": read_artifact(run_id, "manifest.json"),
                "result": read_artifact(run_id, "result.json")}

    @app.get("/api/runs/{run_id}/result")
    def get_result(run_id: str, token: Token = Depends(token_for("run:read"))):
        db = ledger()
        try:
            check_repo(token, run_row(db, run_id)["repo"])
        finally:
            db.close()
        result = read_artifact(run_id, "result.json")
        if result is None:
            raise HTTPException(404, f"run {run_id} has no result yet")
        return result

    @app.get("/api/runs/{run_id}/fix-prompt", response_class=PlainTextResponse)
    def get_fix_prompt(run_id: str, token: Token = Depends(token_for("run:read"))):
        db = ledger()
        try:
            check_repo(token, run_row(db, run_id)["repo"])
        finally:
            db.close()
        path = _run_dir(home, run_id) / "fix-prompt.md"
        if not path.is_file():
            raise HTTPException(404, f"run {run_id} has no fix-prompt")
        return path.read_text()

    @app.get("/api/runs/{run_id}/scenarios/{scenario_id}")
    def get_run_scenario(run_id: str, scenario_id: str,
                         token: Token = Depends(token_for("run:read"))):
        """The scenario document the run executed: steps and the expected values."""
        db = ledger()
        try:
            check_repo(token, run_row(db, run_id)["repo"])
        finally:
            db.close()
        try:
            target = _inside(_run_dir(home, run_id),
                             f"scenarios/{scenario_id}/scenario.yaml")
        except HTTPException as exc:
            raise HTTPException(404, f"scenario not found: {scenario_id}") from exc
        if not target.is_file():
            raise HTTPException(404, f"scenario not found: {scenario_id}")
        doc = yaml.safe_load(target.read_text()) or {}
        return {"id": doc.get("id"), "title": doc.get("title"), "driver": doc.get("driver"),
                "steps": doc.get("steps"), "expected": doc.get("expected")}

    @app.get("/api/runs/{run_id}/evidence/{path:path}")
    def get_evidence(run_id: str, path: str,
                     token: Token = Depends(token_for("evidence:read"))):
        db = ledger()
        try:
            row = run_row(db, run_id)
        finally:
            db.close()
        try:
            authorize(token, "evidence:read", row["repo"])
        except AuthError as exc:
            raise HTTPException(exc.status, exc.detail) from exc
        parts = Path(path).parts
        # `evidence:read` only covers scenario evidence; logs have their own scope.
        if len(parts) < 3 or parts[0] != "scenarios" or "logs" in parts:
            raise HTTPException(400, "evidence lives under scenarios/<id>/; logs use /logs/")
        target = _inside(_run_dir(home, run_id), path)
        if not target.is_file():
            raise HTTPException(404, f"evidence not found: {path}")
        return FileResponse(target)

    @app.get("/api/runs/{run_id}/logs/{path:path}")
    def get_log(run_id: str, path: str, token: Token = Depends(token_for("logs:read"))):
        db = ledger()
        try:
            row = run_row(db, run_id)
        finally:
            db.close()
        try:
            authorize(token, "logs:read", row["repo"])
        except AuthError as exc:
            raise HTTPException(exc.status, exc.detail) from exc
        parts = Path(path).parts
        if len(parts) < 4 or parts[0] != "scenarios" or parts[-2] != "logs":
            raise HTTPException(400, "logs live under scenarios/<id>/logs/<file>")
        target = _inside(_run_dir(home, run_id), path)
        if not target.is_file():
            raise HTTPException(404, f"log not found: {path}")
        return FileResponse(target)

    @app.get("/api/scenarios")
    def list_scenarios(repo: str, token: Token = Depends(token_for("run:read"))):
        config = repo_config(home, repo)
        if config is None:
            raise HTTPException(404, f"repo {repo!r} is not in ~/.varmistin/repos.yaml")
        check_repo(token, repo)
        directory = config.path / ".varmistin" / "scenarios"
        saved = []
        for path in sorted(directory.glob("*.yaml")) if directory.is_dir() else []:
            saved.append({"id": path.stem, "yaml": path.read_text()})
        return {"repo": repo, "saved": saved}

    @app.get("/api/handoffs")
    def list_handoffs(token: Token = Depends(token_for("run:read"))):
        db = ledger()
        try:
            rows = db.handoffs()
            for row in rows:
                run = db.run(row["run_id"]) or {}
                row["repo"] = run.get("repo")
        finally:
            db.close()
        return {"handoffs": [row for row in rows if token.allows("run:read", row.get("repo"))]}

    @app.post("/api/scenarios/{run_id}/{scenario_id}/approve")
    def approve(run_id: str, scenario_id: str, body: ApproveRequest | None = None,
                token: Token = Depends(token_for("run:write"))):
        db = ledger()
        try:
            row = run_row(db, run_id)
        finally:
            db.close()
        try:
            authorize(token, "run:write", row["repo"])
        except AuthError as exc:
            raise HTTPException(exc.status, exc.detail) from exc
        config = repo_config(home, row["repo"])
        if config is None:
            raise HTTPException(409, f"repo {row['repo']!r} is not in ~/.varmistin/repos.yaml")
        ids = [scenario_id, *((body.ids if body else None) or [])]
        written = generator.approve_proposed(run_id, config.path, home, ids)
        return {"approved": [path.stem for path in written]}

    @app.post("/api/runs/{run_id}/handoff")
    def create_handoff(run_id: str, body: HandoffRequest,
                       token: Token = Depends(token_for("run:write"))):
        db = ledger()
        try:
            row = run_row(db, run_id)
        finally:
            db.close()
        try:
            authorize(token, "run:write", row["repo"])
        except AuthError as exc:
            raise HTTPException(exc.status, exc.detail) from exc
        try:
            return handoff.handoff(home, run_id, body.scenario, None, body.assignee,
                                   kanban=body.kanban)
        except ConfigError as exc:
            raise HTTPException(409, str(exc)) from exc

    @app.post("/api/runs/{run_id}/stop")
    def stop(run_id: str, token: Token = Depends(token_for("run:write"))):
        db = ledger()
        try:
            row = run_row(db, run_id)
            try:
                authorize(token, "run:write", row["repo"])
            except AuthError as exc:
                raise HTTPException(exc.status, exc.detail) from exc
            stopped = db.stop(run_id)
        finally:
            db.close()
        return {"run_id": run_id, "superseded": stopped}

    return app
