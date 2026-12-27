"""HTTP driver, executed inside `varmistin-runner:1` (design 12 §3, 11 §6).

A step performs a request; an `http` criterion either checks a saved step response (`step`)
or performs its own request (`method` + `path`). Request/response pairs are the evidence.
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

from .evidence import redact

_SAFE_HEADERS = ("content-type", "content-length", "location", "cache-control")


def _request(base_url: str, method: str, path: str, payload, timeout_s: float) -> dict:
    url = base_url.rstrip("/") + (path if path.startswith("/") else "/" + path)
    data = None
    headers = {"Accept": "application/json, text/plain, */*"}
    if payload is not None:
        data = json.dumps(payload).encode()
        headers["Content-Type"] = "application/json"
    request = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(request, timeout=timeout_s) as response:
            raw = response.read().decode(errors="replace")
            return {"status": response.status, "headers": _headers(response.headers),
                    "body": raw[:20000], "url": url, "method": method}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode(errors="replace")
        return {"status": exc.code, "headers": _headers(exc.headers), "body": raw[:20000],
                "url": url, "method": method}
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise ConnectionError(f"{method} {url}: {exc}") from exc


def _headers(headers) -> dict:
    return {key.lower(): value for key, value in headers.items()
            if key.lower() in _SAFE_HEADERS}


def _json_path(body: str, path: str):
    try:
        value = json.loads(body)
    except ValueError:
        return None, "body is not JSON"
    for part in [p for p in path.split(".") if p]:
        try:
            value = value[int(part)] if isinstance(value, list) else value[part]
        except (KeyError, IndexError, TypeError, ValueError):
            return None, f"json_path {path} not found"
    return value, None


def _pair_rel(scenario_id: str, name: str) -> str:
    return f"scenarios/{scenario_id}/http/{name}.json"


def _write_pair(out: Path, rel: str, request_meta: dict, response: dict) -> None:
    path = out / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(redact(json.dumps({
        "request": {"method": response["method"], "url": response["url"]},
        "response": {"status": response["status"], "headers": response["headers"],
                     "body": response["body"]},
    }, indent=2, ensure_ascii=False)) + "\n")


def run_http(doc: dict, base_url: str, out_dir, secrets: dict | None = None) -> dict:
    out = Path(out_dir)
    scenario_id = doc["id"]
    criteria: list[dict] = []
    evidence: list[tuple] = []
    steps_error = None
    saved: list[dict] = []

    try:
        for index, step in enumerate(doc["steps"], start=1):
            if step["action"] != "request":
                raise ValueError(f"unsupported action: {step['action']}")
            response = _request(base_url, step["method"], step["path"], step.get("json"),
                                (step.get("timeout_ms") or 5000) / 1000)
            name = step.get("save_as") or f"step-{index}"
            rel = _pair_rel(scenario_id, name)
            saved.append({"response": response, "rel": rel})
            _write_pair(out, rel, step, response)
            evidence.append((scenario_id, None, rel))
    except (ConnectionError, ValueError) as exc:
        steps_error = str(exc)[:300]
        logs = out / "scenarios" / scenario_id / "logs"
        logs.mkdir(parents=True, exist_ok=True)
        (logs / "steps.log").write_text(redact(steps_error) + "\n")
        evidence.append((scenario_id, None, f"scenarios/{scenario_id}/logs/steps.log"))
        for criterion in doc["expected"]:
            criteria.append({"id": criterion["id"], "outcome": "blocked", "observed": None,
                             "evidence": [f"scenarios/{scenario_id}/logs/steps.log"],
                             "error": steps_error})
        return {"criteria": criteria, "evidence": evidence, "steps_error": steps_error}

    for criterion in doc["expected"]:
        criteria.append(_evaluate(doc, criterion, base_url, out, saved, secrets))
        for rel_path in criteria[-1]["evidence"]:
            evidence.append((scenario_id, criterion["id"], rel_path))
    return {"criteria": criteria, "evidence": evidence, "steps_error": None}


def _evaluate(doc: dict, criterion: dict, base_url: str, out: Path, saved: list[dict],
              secrets: dict | None) -> dict:
    check = criterion["check"]
    scenario_id = doc["id"]
    result = {"id": criterion["id"], "outcome": "inconclusive", "observed": None, "evidence": []}
    pair_rel = None
    try:
        if check.get("method") and check.get("path"):
            response = _request(base_url, check["method"], check["path"], None,
                                (check.get("timeout_ms") or 5000) / 1000)
            pair_rel = _pair_rel(scenario_id, criterion["id"].lower())
            _write_pair(out, pair_rel, check, response)
        else:
            index = int(check.get("step") or 1)
            response = saved[index - 1]["response"]
            pair_rel = saved[index - 1]["rel"]
    except (ConnectionError, IndexError) as exc:
        result["error"] = redact(str(exc), secrets)
        result["reason"] = "request did not complete"
        return result

    observed = [f"status {response['status']}"]
    ok = True
    if check.get("status") is not None and response["status"] != check["status"]:
        ok = False
    if check.get("json_path"):
        value, error = _json_path(response["body"], check["json_path"])
        if error:
            ok = False
            observed.append(error)
        else:
            observed.append(f"{check['json_path']}={value!r}")
            expected = check.get("expected")
            if isinstance(value, bool) or isinstance(expected, bool):
                ok = ok and value == expected
            else:
                ok = ok and str(value) == str(expected)
    result["outcome"] = "passed" if ok else "bugs"
    result["observed"] = redact("; ".join(observed), secrets)
    log_rel = f"scenarios/{scenario_id}/logs/{criterion['id'].lower()}.log"
    log_path = out / log_rel
    log_path.parent.mkdir(parents=True, exist_ok=True)
    log_path.write_text(redact(json.dumps({"criterion": criterion["id"],
                                           "outcome": result["outcome"],
                                           "observed": result["observed"]},
                                          indent=2, ensure_ascii=False)) + "\n")
    if pair_rel:
        result["evidence"].append(pair_rel)
    result["evidence"].append(log_rel)
    return result


def main() -> int:
    job = json.loads(sys.stdin.read())
    out = Path(job["out"])
    doc = job["scenario"]
    result = run_http(doc, job["base_url"], out, job.get("secrets"))
    payload = {"scenario": doc["id"], "criteria": result["criteria"],
               "evidence": result["evidence"], "steps_error": result["steps_error"],
               "tool_versions": {"python": sys.version.split()[0]}}
    directory = out / "scenarios" / doc["id"]
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "runner-result.json").write_text(json.dumps(payload, indent=2) + "\n")
    print(json.dumps(payload))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
