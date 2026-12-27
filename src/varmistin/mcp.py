"""Minimal MCP stdio server with the six tools of design 14 §3.

Speaks newline-delimited JSON-RPC 2.0 on stdin/stdout; everything human-readable goes to
stderr so the protocol stream stays clean. No third-party MCP SDK: the six tools and the
handshake are all this server needs.
"""

from __future__ import annotations

import contextlib
import io
import json
import sys
from pathlib import Path

from . import __version__, generator, handoff
from .config import ConfigError, repo_config
from .ledger import Ledger

PROTOCOL = "2025-06-18"

TOOLS = [
    {
        "name": "varmistin_verify",
        "description": "Run the repo's approved scenarios in the Docker sandbox; result JSON.",
        "inputSchema": {"type": "object", "properties": {
            "repo": {"type": "string", "description": "repo path (default: cwd)"},
            "scenario": {"type": "string", "description": "single scenario id"},
            "generate": {"type": "boolean", "description": "generate proposed scenarios too"},
            "instructions": {"type": "string"},
        }},
    },
    {
        "name": "varmistin_run_get",
        "description": "Status and result of one run.",
        "inputSchema": {"type": "object", "properties": {"run_id": {"type": "string"}},
                        "required": ["run_id"]},
    },
    {
        "name": "varmistin_scenarios_list",
        "description": "Saved scenarios of a repo, or a run's proposed scenarios.",
        "inputSchema": {"type": "object", "properties": {
            "repo": {"type": "string"}, "run_id": {"type": "string"}}},
    },
    {
        "name": "varmistin_scenario_approve",
        "description": "Approve a run's proposed scenario into the library. Needs confirm: true.",
        "inputSchema": {"type": "object", "properties": {
            "run_id": {"type": "string"}, "scenario_id": {"type": "string"},
            "confirm": {"type": "boolean"}},
            "required": ["run_id", "scenario_id", "confirm"]},
    },
    {
        "name": "varmistin_handoff",
        "description": "Create a kanban card / repair package for a failing scenario (confirm).",
        "inputSchema": {"type": "object", "properties": {
            "run_id": {"type": "string"}, "scenario_id": {"type": "string"},
            "kanban": {"type": "boolean"}, "confirm": {"type": "boolean"}},
            "required": ["run_id", "confirm"]},
    },
    {
        "name": "varmistin_fix_prompt",
        "description": "Return the fix-prompt a run wrote for its failing scenarios.",
        "inputSchema": {"type": "object", "properties": {
            "run_id": {"type": "string"}, "scenario_id": {"type": "string"}},
            "required": ["run_id"]},
    },
]


def _text(text: str, error: bool = False) -> dict:
    return {"content": [{"type": "text", "text": text}], "isError": error}


def _home(home) -> Path:
    return Path(home)


def _verify(args: dict, home) -> dict:
    from . import cli  # local: cli imports this module only inside cmd_mcp

    repo = str(Path(args.get("repo") or ".").resolve())
    argv = ["verify", "--json", "--repo", repo]
    if args.get("scenario"):
        argv += ["--scenario", args["scenario"]]
    if args.get("generate"):
        argv.append("--generate")
    if args.get("instructions"):
        argv += ["--instructions", args["instructions"]]
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        code = cli.main(argv)
    output = buffer.getvalue().strip()
    if not output:
        return _text(f"verify exited {code} without a result (see stderr)", error=code != 0)
    return _text(output, error=code not in (0, 2))


def _run_get(args: dict, home) -> dict:
    db = Ledger(_home(home) / "ledger.db")
    try:
        row = db.run(args["run_id"])
        if row is None:
            return _text(f"run not found: {args['run_id']}", error=True)
        scenarios = db.scenario_rows(args["run_id"])
    finally:
        db.close()
    result_path = _home(home) / "runs" / args["run_id"] / "result.json"
    result = json.loads(result_path.read_text()) if result_path.is_file() else None
    return _text(json.dumps({"run": row, "scenarios": scenarios, "result": result},
                            ensure_ascii=False, indent=2))


def _scenarios_list(args: dict, home) -> dict:
    if args.get("run_id"):
        run_dir = _home(home) / "runs" / args["run_id"]
        if not run_dir.is_dir():
            return _text(f"run not found: {args['run_id']}", error=True)
        proposed = generator.load_proposed(run_dir)
        return _text(json.dumps([{"id": item["doc"]["id"], "proposed": True}
                                 for item in proposed], ensure_ascii=False))
    repo = str(Path(args.get("repo") or ".").resolve())
    directory = Path(repo) / ".varmistin" / "scenarios"
    return _text(json.dumps([{"id": path.stem, "path": str(path)}
                             for path in sorted(directory.glob("*.yaml"))], ensure_ascii=False))


def _approve(args: dict, home) -> dict:
    if args.get("confirm") is not True:
        return _text("confirm: true is required to approve a scenario", error=True)
    repo = repo_config(_home(home), _repo_of_run(home, args["run_id"]))
    if repo is None:
        return _text("run's repo is not in ~/.varmistin/repos.yaml", error=True)
    written = generator.approve_proposed(args["run_id"], repo.path, home, [args["scenario_id"]])
    return _text(json.dumps({"approved": [path.stem for path in written]}))


def _handoff(args: dict, home) -> dict:
    if args.get("confirm") is not True:
        return _text("confirm: true is required to create a handoff", error=True)
    result = handoff.handoff(home, args["run_id"], args.get("scenario_id"),
                             kanban=bool(args.get("kanban", True)))
    return _text(json.dumps({key: result[key] for key in ("run_id", "scenario", "title",
                                                         "ref", "path")}))


def _fix_prompt(args: dict, home) -> dict:
    path = _home(home) / "runs" / args["run_id"] / "fix-prompt.md"
    if not path.is_file():
        return _text(f"no fix-prompt in run {args['run_id']}", error=True)
    text = path.read_text()
    if args.get("scenario_id"):
        blocks = text.split("\n## Scenario ")
        wanted = [block for block in blocks[1:] if block.startswith(f"`{args['scenario_id']}`")]
        text = "\n".join([blocks[0], *wanted]) if wanted else text
    return _text(text)


def _repo_of_run(home, run_id: str) -> str:
    db = Ledger(_home(home) / "ledger.db")
    try:
        row = db.run(run_id)
    finally:
        db.close()
    if row is None:
        raise ConfigError(f"run not found: {run_id}")
    return row["repo"]


_HANDLERS = {
    "varmistin_verify": _verify,
    "varmistin_run_get": _run_get,
    "varmistin_scenarios_list": _scenarios_list,
    "varmistin_scenario_approve": _approve,
    "varmistin_handoff": _handoff,
    "varmistin_fix_prompt": _fix_prompt,
}


def handle(request: dict, home) -> dict | None:
    """One JSON-RPC request -> response (None for notifications)."""
    method = request.get("method")
    request_id = request.get("id")
    if method == "initialize":
        params = request.get("params") or {}
        version = params.get("protocolVersion") or PROTOCOL
        return {"jsonrpc": "2.0", "id": request_id, "result": {
            "protocolVersion": version,
            "capabilities": {"tools": {}},
            "serverInfo": {"name": "varmistin", "version": __version__}}}
    if method == "ping":
        return {"jsonrpc": "2.0", "id": request_id, "result": {}}
    if method in ("notifications/initialized", "notifications/cancelled"):
        return None
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": request_id, "result": {"tools": TOOLS}}
    if method == "tools/call":
        params = request.get("params") or {}
        handler = _HANDLERS.get(params.get("name"))
        if handler is None:
            return {"jsonrpc": "2.0", "id": request_id,
                    "error": {"code": -32602, "message": f"unknown tool {params.get('name')!r}"}}
        try:
            result = handler(params.get("arguments") or {}, home)
        except (Exception, SystemExit) as exc:  # one bad call must not kill the server
            result = _text(f"{type(exc).__name__}: {exc}", error=True)
        return {"jsonrpc": "2.0", "id": request_id, "result": result}
    if request_id is None:
        return None
    return {"jsonrpc": "2.0", "id": request_id,
            "error": {"code": -32601, "message": f"method not found: {method}"}}


def serve(home, stdin=None, stdout=None) -> int:
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    for line in stdin:
        line = line.strip()
        if not line:
            continue
        try:
            request = json.loads(line)
        except json.JSONDecodeError as exc:
            print(f"varmistin mcp: invalid JSON: {exc}", file=sys.stderr)
            continue
        response = handle(request, home)
        if response is not None:
            stdout.write(json.dumps(response, ensure_ascii=False) + "\n")
            stdout.flush()
    return 0
