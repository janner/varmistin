"""CLI driver: `run` steps and exit/file criteria via docker exec in the app container.

Design 12 §3, 11 §6. The app container owns the repo at /app; the host only writes logs.
"""

from __future__ import annotations

import json
import shlex
from pathlib import Path

from . import provisioner
from .config import ConfigError
from .evidence import redact
from .scenario import substitute

APP_ROOT = Path("/app")
_CSV_ROWS = "import csv,sys;print(len(list(csv.reader(open(sys.argv[1])))))"
_JSON_GET = ("import json,sys;d=json.load(open(sys.argv[1]));"
             "p=[x for x in sys.argv[2].split('.') if x];"
             "exec('for k in p:\\n d=d[int(k)] if isinstance(d,list) else d[k]');"
             "print(json.dumps(d) if not isinstance(d,str) else d)")


def _app_path(value: str, base_url: str, secrets: dict | None) -> str:
    path = substitute(value, base_url, APP_ROOT, secrets)
    if path.startswith("/app"):
        return path
    if path.startswith("/"):
        raise ConfigError(f"file path must stay inside /app: {value}")
    return f"/app/{path.lstrip('./')}"


def _exec(env, command: str, timeout_s: int = 120):
    proc = provisioner.exec_app(env, command, timeout_s)
    return proc


def _parse_dot(stdout: str):
    text = stdout.strip().splitlines()[-1] if stdout.strip() else ""
    try:
        return json.loads(text)
    except ValueError:
        return text


def _file_check(env, check: dict, base_url: str, secrets: dict | None,
                timeout_s: int) -> tuple[bool, str, str | None]:
    """Return (ok, observed, file_dump_text)."""
    path = _app_path(check["path"], base_url, secrets)
    quoted = shlex.quote(path)
    matcher = check.get("matcher")
    expected = check.get("expected")
    if matcher == "exists":
        exists = _exec(env, f"test -e {quoted}", timeout_s).returncode == 0
        return exists == (expected is not False), f"{path} exists={exists}", None
    read = _exec(env, f"head -c 1048576 {quoted}", timeout_s)
    dump = read.stdout if read.returncode == 0 else None
    if matcher == "csv_rows":
        proc = _exec(env, f"python -c {shlex.quote(_CSV_ROWS)} {quoted}", timeout_s)
        if proc.returncode != 0:
            return False, f"cannot count csv rows: {proc.stderr.strip()[:200]}", dump
        rows = int(_parse_dot(proc.stdout))
        return rows == int(expected), f"{path} rows={rows}", dump
    if matcher == "json_path":
        proc = _exec(env, f"python -c {shlex.quote(_JSON_GET)} {quoted} "
                          f"{shlex.quote(str(check.get('json_path') or ''))}", timeout_s)
        if proc.returncode != 0:
            return False, f"cannot read json_path: {proc.stderr.strip()[:200]}", dump
        value = _parse_dot(proc.stdout)
        return str(value) == str(expected), f"{path} json={value!r}", dump
    if matcher == "contains":
        ok = _exec(env, f"grep -qF -- {shlex.quote(str(expected))} {quoted}",
                   timeout_s).returncode == 0
        return ok, f"{path} contains {expected!r}: {ok}", dump
    if matcher == "regex":
        ok = _exec(env, f"grep -qE -- {shlex.quote(str(expected))} {quoted}",
                   timeout_s).returncode == 0
        return ok, f"{path} matches /{expected}/: {ok}", dump
    raise ConfigError(f"unsupported file matcher: {matcher}")


def run_cli(doc: dict, env, run_dir, base_url: str = "", secrets: dict | None = None) -> dict:
    scenario_id = doc["id"]
    run_dir = Path(run_dir)
    logs = run_dir / "scenarios" / scenario_id / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    criteria: list[dict] = []
    evidence: list[tuple] = []
    steps: list[dict] = []
    steps_error = None
    timeout_s = int(doc.get("timeout_s") or 120)

    for index, step in enumerate(doc["steps"], start=1):
        argv = [substitute(arg, base_url, APP_ROOT, secrets) for arg in step["argv"]]
        cwd = substitute(step.get("cwd") or "{{repo}}", base_url, APP_ROOT, secrets)
        command = f"cd {shlex.quote(cwd)} && {shlex.join(argv)}"
        proc = _exec(env, command, timeout_s)
        name = step.get("save_as") or f"step-{index}"
        rel = f"scenarios/{scenario_id}/logs/{name}.log"
        (run_dir / rel).write_text(redact(
            f"$ {command}\n\n# exit {proc.returncode}\n\n## stdout\n{proc.stdout}\n"
            f"\n## stderr\n{proc.stderr}", secrets) + "\n")
        evidence.append((scenario_id, None, rel))
        steps.append({"index": index, "exit": proc.returncode,
                      "stdout": redact(proc.stdout, secrets)[-2000:],
                      "stderr": redact(proc.stderr, secrets)[-2000:], "evidence": rel})
        if proc.returncode == 127:
            steps_error = f"step {index}: command not found"
            break

    if steps_error:
        for criterion in doc["expected"]:
            criteria.append({"id": criterion["id"], "outcome": "blocked", "observed": None,
                             "evidence": [steps[-1]["evidence"]], "error": steps_error})
        return {"criteria": criteria, "evidence": evidence, "steps_error": steps_error,
                "steps": steps}

    for criterion in doc["expected"]:
        check = criterion["check"]
        result = {"id": criterion["id"], "observed": None, "evidence": []}
        if check["kind"] == "exit":
            index = int(check.get("step") or len(steps) or 1)
            if not 1 <= index <= len(steps):
                result.update(outcome="inconclusive", reason="exit check step out of range")
            else:
                step = steps[index - 1]
                result["outcome"] = ("passed" if step["exit"] == check["expected"] else "bugs")
                result["observed"] = f"step {index} exit {step['exit']}"
                result["evidence"].append(step["evidence"])
        elif check["kind"] == "file":
            ok, observed, dump = _file_check(env, check, base_url, secrets, timeout_s)
            result["outcome"] = "passed" if ok else "bugs"
            result["observed"] = redact(observed, secrets)
            log_rel = f"scenarios/{scenario_id}/logs/{criterion['id'].lower()}.log"
            (run_dir / log_rel).write_text(redact(json.dumps(result, indent=2,
                                                             ensure_ascii=False)) + "\n")
            result["evidence"].append(log_rel)
            if dump is not None:
                name = Path(check["path"]).name or "file"
                dump_rel = f"scenarios/{scenario_id}/logs/{criterion['id'].lower()}-{name}"
                (run_dir / dump_rel).write_text(redact(dump, secrets))
                result["evidence"].append(dump_rel)
        else:
            result.update(outcome="inconclusive",
                          reason=f"cli driver cannot run {check['kind']} checks")
        for rel_path in result["evidence"]:
            evidence.append((scenario_id, criterion["id"], rel_path))
        criteria.append(result)
    return {"criteria": criteria, "evidence": evidence, "steps_error": None, "steps": steps}
