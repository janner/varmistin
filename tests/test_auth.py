"""Auth and JSON-API: 401 without a token, 403 without scope or repo ACL (design 14 §6)."""

import contextlib
import json
import stat
import threading
import time
import urllib.error
import urllib.request

import pytest
import uvicorn
import yaml
from fastapi import HTTPException

from varmistin.auth import AuthError, add_token, authenticate, authorize, load_tokens
from varmistin.config import ConfigError
from varmistin.ledger import Ledger
from varmistin.serve import _inside, create_app

WRITER = "writer-token"
READER = "reader-token"


def make_home(tmp_path):
    home = tmp_path / "home"
    run_dir = home / "runs" / "r-1" / "scenarios" / "s1"
    (run_dir / "screenshots").mkdir(parents=True)
    (run_dir / "screenshots" / "e1.png").write_bytes(b"png")
    (run_dir / "logs").mkdir()
    (run_dir / "logs" / "e1.log").write_text("log line")
    (run_dir / "scenario.yaml").write_text("id: s1\n")
    (home / "runs" / "r-1" / "result.json").write_text(json.dumps(
        {"run_id": "r-1", "repo": "demo", "revision": {}, "outcome": "bugs", "scenarios": []}))
    tokens = {
        "tokens": [
            {"name": "writer", "token": WRITER, "role": "writer", "repos": []},
            {"name": "reader", "token": READER, "role": "reader", "repos": ["other"]},
        ]
    }
    (home / "auth.yaml").write_text(yaml.safe_dump(tokens))
    (home / "auth.yaml").chmod(0o600)
    db = Ledger(home / "ledger.db")
    db.create_run("r-1", "demo", {"head": "abc"}, "fp")
    db.finish("r-1", "bugs", home / "runs" / "r-1" / "manifest.json")
    db.create_run("r-2", "demo", {"head": "def"}, "fp")
    db.close()
    return home


@contextlib.contextmanager
def running(app):
    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="error")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(200):
        if server.started:
            break
        time.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        thread.join(5)


def call(base, path, token=None, method="GET", payload=None):
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(base + path, method=method, data=data)
    if data is not None:
        request.add_header("Content-Type", "application/json")
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, response.read()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read()


@pytest.fixture()
def api(tmp_path):
    home = make_home(tmp_path)
    with running(create_app(home)) as base:
        yield base, home


def test_missing_and_unknown_tokens_are_401(api):
    base, _ = api
    assert call(base, "/api/runs")[0] == 401
    assert call(base, "/api/runs", token="nope")[0] == 401
    assert call(base, "/api/runs", token=WRITER)[0] == 200


def test_reader_without_the_repo_is_403_and_writer_with_repo_is_200(api):
    base, _ = api
    evidence = "/api/runs/r-1/evidence/scenarios/s1/screenshots/e1.png"
    assert call(base, evidence, token=READER)[0] == 403
    status, body = call(base, evidence, token=WRITER)
    assert status == 200 and body == b"png"


def test_reader_scope_cannot_write(api):
    base, _ = api
    assert call(base, "/api/runs/r-2/stop", token=READER, method="POST")[0] == 403
    assert call(base, "/api/runs/r-2/handoff", token=READER, method="POST",
                payload={"kanban": False})[0] == 403


def test_evidence_and_logs_need_their_scope(tmp_path):
    home = make_home(tmp_path)
    (home / "auth.yaml").write_text(yaml.safe_dump({"tokens": [
        {"name": "runs-only", "token": "runs-only", "role": "reader",
         "scope": ["run:read"], "repos": []},
        {"name": "evidence-only", "token": "evidence-only", "role": "reader",
         "scope": ["evidence:read"], "repos": []},
    ]}))
    (home / "auth.yaml").chmod(0o600)
    with running(create_app(home)) as base:
        evidence = "/api/runs/r-1/evidence/scenarios/s1/screenshots/e1.png"
        log = "/api/runs/r-1/logs/scenarios/s1/logs/e1.log"
        assert call(base, evidence, token="runs-only")[0] == 403
        assert call(base, log, token="runs-only")[0] == 403
        assert call(base, evidence, token="evidence-only")[0] == 200
        assert call(base, log, token="evidence-only")[0] == 403


def test_evidence_scope_covers_only_the_scenario_tree(tmp_path):
    home = make_home(tmp_path)
    (home / "auth.yaml").write_text(yaml.safe_dump({"tokens": [
        {"name": "evidence-only", "token": "evidence-only", "role": "reader",
         "scope": ["evidence:read"], "repos": []},
    ]}))
    (home / "auth.yaml").chmod(0o600)
    with running(create_app(home)) as base:
        for path in ("scenarios/s1/scenario.yaml", "scenarios/s1/screenshots/e1.png"):
            assert call(base, f"/api/runs/r-1/evidence/{path}", token="evidence-only")[0] == 200
        for path in ("result.json", "manifest.json", "scenarios/s1/logs/e1.log"):
            assert call(base, f"/api/runs/r-1/evidence/{path}", token="evidence-only")[0] == 400


def test_list_runs_applies_the_repo_acl_in_sql(tmp_path):
    home = make_home(tmp_path)
    db = Ledger(home / "ledger.db")
    for index in range(101):  # newer runs of another repo would push the demo rows out
        db.create_run(f"r-x{index}", "other", {"head": "x"}, "fp")
        db.finish(f"r-x{index}", "passed", home / "runs" / "x" / "manifest.json")
    db.close()
    (home / "auth.yaml").write_text(yaml.safe_dump({"tokens": [
        {"name": "demo-only", "token": "demo-only", "role": "reader", "repos": ["demo"]},
    ]}))
    (home / "auth.yaml").chmod(0o600)
    with running(create_app(home)) as base:
        status, body = call(base, "/api/runs", token="demo-only")
    assert status == 200
    assert {row["id"] for row in json.loads(body)["runs"]} == {"r-1", "r-2"}


def test_stop_marks_the_run_superseded(api):
    base, home = api
    status, body = call(base, "/api/runs/r-2/stop", token=WRITER, method="POST")
    assert status == 200 and json.loads(body)["superseded"] is True
    db = Ledger(home / "ledger.db")
    row = db.run("r-2")
    db.close()
    assert row["outcome"] == "superseded"


def test_evidence_paths_cannot_escape_the_run(tmp_path):
    run_dir = tmp_path / "run"
    run_dir.mkdir()
    with pytest.raises(HTTPException):
        _inside(run_dir, "../../etc/passwd")
    with pytest.raises(HTTPException):
        _inside(run_dir, str(tmp_path / "run" / "x"))
    (run_dir / "link.png").symlink_to(tmp_path / "elsewhere.png")
    with pytest.raises(HTTPException):
        _inside(run_dir, "link.png")


def test_auth_file_must_be_0600(tmp_path):
    home = make_home(tmp_path)
    (home / "auth.yaml").chmod(stat.S_IRUSR | stat.S_IWUSR | stat.S_IRGRP | stat.S_IROTH)
    with pytest.raises(ConfigError):
        load_tokens(home)


def test_token_add_writes_0600_and_the_token_authenticates(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    value = add_token(home, "ci", "reader", ["demo"])
    assert stat.S_IMODE((home / "auth.yaml").stat().st_mode) == 0o600
    token = authenticate(load_tokens(home), f"Bearer {value}")
    assert token.name == "ci"
    authorize(token, "evidence:read", "demo")
    with pytest.raises(AuthError):
        authorize(token, "evidence:read", "other")
    with pytest.raises(AuthError):
        authorize(token, "run:write", "demo")
