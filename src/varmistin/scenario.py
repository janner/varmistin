"""Scenario loading, the shared approval gate and lint L1-L8 (design 11 §2, 12 §2)."""

from __future__ import annotations

import hashlib
import importlib.resources
import json
import re
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator

from .config import ConfigError

SUPPORTED_DRIVERS = ("browser", "http", "cli")
SUPPORTED_CHECKS = ("assertion", "http", "file", "exit", "visual")
MATCHERS = (
    "have_text", "contain_text", "be_visible", "have_value",
    "csv_rows", "json_path", "exists", "contains", "regex",
)
_ASSERTION_MATCHERS = ("have_text", "contain_text", "be_visible", "have_value")
_FILE_MATCHERS = ("exists", "csv_rows", "json_path", "contains", "regex")

_DRIVER_STEPS = {
    "browser": ("goto", "click", "fill", "reload"),
    "cli": ("run",),
    "http": ("request",),
}
_DRIVER_CHECKS = {
    "browser": ("assertion", "visual"),
    "cli": ("exit", "file"),
    "http": ("http",),
}
_SECRET_LIKE = re.compile(
    r"(?i)(sk-[a-z0-9]{8,}|ghp_[a-z0-9]{20,}|github_pat_\S+|bearer\s+\S{8,}"
    r"|(password|passwd|token|secret|api[_-]?key)\s*[:=]\s*\S{4,})"
)
_SECRET_REF = re.compile(r"\{\{secret:([A-Z][A-Z0-9_]*)\}\}")
_LOGIN_TEXT = re.compile(r"(?i)(log\s?in|sign\s?in|password|credential)")


def scenario_hash(path) -> str:
    return "sha256:" + hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_schema() -> dict:
    """The canonical schema ships inside the package, so installs and repos both work."""
    path = importlib.resources.files("varmistin").joinpath("schema/scenario.v1.json")
    return json.loads(path.read_text())


def validate_scenario(doc, path, schema: dict) -> None:
    if not isinstance(doc, dict):
        raise ConfigError(f"{path}: scenario must be a mapping")
    if doc.get("version") != 1:
        raise ConfigError(f"{path}: unsupported scenario version {doc.get('version')!r}")
    errors = sorted(Draft202012Validator(schema).iter_errors(doc), key=str)
    if errors:
        first = errors[0]
        location = "/".join(str(p) for p in first.absolute_path)
        raise ConfigError(f"{path}: invalid scenario at {location}: {first.message}")


def read_approvals(path) -> dict:
    path = Path(path)
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text())
    except json.JSONDecodeError as exc:
        raise ConfigError(f"{path}: invalid approvals JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"{path}: approvals must be an object of id -> hash")
    return data


def write_approvals(path, approvals: dict) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(dict(sorted(approvals.items())), indent=2) + "\n")
    tmp.replace(path)


def _has_locator(spec: dict) -> bool:
    return any(key in spec for key in ("role", "label", "text"))


def _negative(criterion: dict) -> bool:
    """L6: a boundary/negative criterion exists (4xx, non-zero exit, invalid marker)."""
    check = criterion["check"]
    if check["kind"] == "exit":
        return check.get("expected") != 0
    if check["kind"] == "http":
        return (check.get("status") or 0) >= 400
    value = str(check.get("expected", ""))
    return bool(re.search(r"(?i)(invalid|error|reject|fail|denied|missing"
                          r"|not\s+eligible|not\s+allowed|required)", value))


def lint_problems(doc: dict, spec=None, change_context: dict | None = None) -> list[str]:
    """L1-L8 plus the per-driver field rules; the same list gates approve and verify."""
    problems: list[str] = []
    driver = doc.get("driver")
    steps = doc.get("steps") or []
    expected = doc.get("expected") or []

    # L3: 3-7 steps for browser journeys; a CLI/HTTP scenario can be one step (design 11 §2)
    if driver == "browser" and not 3 <= len(steps) <= 7:
        problems.append(f"L3: 3-7 steps required for a browser journey, got {len(steps)}")
    elif not 1 <= len(steps) <= 7:
        problems.append(f"L3: 1-7 steps allowed, got {len(steps)}")

    seen_ids: set[str] = set()
    seen_checks: set[str] = set()
    for criterion in expected:
        cid = criterion.get("id", "?")
        check = criterion.get("check", {})
        kind = check.get("kind")
        if cid in seen_ids:
            problems.append(f"L2: duplicate criterion id {cid}")
        seen_ids.add(cid)
        key = json.dumps(check, sort_keys=True)
        if key in seen_checks:
            problems.append(f"L2: duplicate criterion check on {cid}")
        seen_checks.add(key)
        if "SHALL" not in criterion.get("ears", "") and "TULEE" not in criterion.get("ears", ""):
            problems.append(f"L2: {cid} ears is not an EARS sentence (SHALL/TULEE missing)")

        # L1: every criterion is a mechanical check or a visual rubric
        if kind not in SUPPORTED_CHECKS:
            problems.append(f"L1: {cid} unknown check kind {kind!r}")
            continue
        if driver in _DRIVER_CHECKS and kind not in _DRIVER_CHECKS[driver]:
            problems.append(f"L1: {cid} {kind} check cannot run with driver {driver}")

        if kind == "assertion":
            if check.get("matcher") not in _ASSERTION_MATCHERS:
                problems.append(f"L1: {cid} assertion matcher must be one of {_ASSERTION_MATCHERS}")
            if not _has_locator(check):
                problems.append(f"L1: {cid} assertion needs role, label or text")
            if check.get("matcher") != "be_visible" and "expected" not in check:
                problems.append(f"L1: {cid} assertion needs expected")
            value = check.get("expected")
            if isinstance(value, str) and any(
                step.get("value") == value for step in steps
            ):
                problems.append(f"L2: {cid} asserts the value the scenario itself fills in")
        elif kind == "http":
            if not (check.get("method") and check.get("path")) and not check.get("step"):
                problems.append(f"L1: {cid} http check needs method+path or step")
            if not check.get("status") and not check.get("json_path"):
                problems.append(f"L1: {cid} http check needs status or json_path")
            if check.get("json_path") and "expected" not in check:
                problems.append(f"L1: {cid} json_path needs expected")
        elif kind == "file":
            if not check.get("path"):
                problems.append(f"L1: {cid} file check needs path")
            if check.get("matcher") not in _FILE_MATCHERS:
                problems.append(f"L1: {cid} file matcher must be one of {_FILE_MATCHERS}")
            if check.get("matcher") != "exists" and "expected" not in check:
                problems.append(f"L1: {cid} file matcher needs expected")
        elif kind == "exit":
            if not isinstance(check.get("expected"), int):
                problems.append(f"L1: {cid} exit check needs an integer expected")
        elif kind == "visual":
            if not str(check.get("rubric") or "").strip():
                problems.append(f"L1: {cid} visual check needs a rubric")

    for index, step in enumerate(steps, start=1):
        action = step.get("action")
        if driver in _DRIVER_STEPS and action not in _DRIVER_STEPS[driver]:
            problems.append(f"L1: step {index} action {action!r} does not run with driver {driver}")
        if action == "goto" and not step.get("url"):
            problems.append(f"L1: step {index} goto needs url")
        if action == "click" and not _has_locator(step):
            problems.append(f"L1: step {index} click needs role, label or text")
        if action == "fill":
            if not _has_locator(step):
                problems.append(f"L1: step {index} fill needs role, label or text")
            if "value" not in step:
                problems.append(f"L1: step {index} fill needs value")
        if action == "run" and not step.get("argv"):
            problems.append(f"L1: step {index} run needs argv")
        if action == "request" and not (step.get("method") and step.get("path")):
            problems.append(f"L1: step {index} request needs method and path")

        # L4: only local {{base_url}}/{{repo}} addresses
        url = step.get("url")
        if url and not url.startswith(("{{base_url}}", "{{repo}}")):
            problems.append(
                f"L4: step {index} url must start with {{{{base_url}}}} or {{{{repo}}}}")
        path = step.get("path")
        if path is not None and not path.startswith("/"):
            problems.append(f"L4: step {index} path must be an absolute local path")
        cwd = step.get("cwd")
        if cwd and not cwd.startswith(("{{repo}}", "./")) and ".." in Path(cwd).parts:
            problems.append(f"L4: step {index} cwd must stay inside {{{{repo}}}}")
        for value in [step.get("value", ""), *[str(a) for a in step.get("argv") or []]]:
            scrubbed = _SECRET_REF.sub("", str(value))
            if _SECRET_LIKE.search(scrubbed):
                problems.append(f"L5: step {index} contains a plaintext secret")
            stray = re.findall(r"\{\{[^}]+\}\}", scrubbed)
            if any(token not in ("{{base_url}}", "{{repo}}") for token in stray):
                problems.append(f"L4: step {index} uses an unsupported placeholder {stray}")

    # L5 + L8: secret placeholders must be declared, and masked views are mandatory
    scenario_text = yaml.safe_dump(doc)
    refs = set(_SECRET_REF.findall(scenario_text))
    if refs:
        declared = set(getattr(spec, "secrets", ()) or ())
        unknown = sorted(refs - declared)
        if unknown:
            problems.append(f"L5: undeclared secret placeholder(s) {unknown}")
        if not doc.get("mask_selectors"):
            problems.append("L8: {{secret:*}} requires mask_selectors")
    login_view = any(_LOGIN_TEXT.search(str(step)) for step in steps)
    if login_view and not doc.get("mask_selectors"):
        problems.append("L8: a login view requires mask_selectors")
    for criterion in expected:
        rubric = str(criterion.get("check", {}).get("rubric") or "")
        if rubric and _LOGIN_TEXT.search(rubric):
            problems.append(f"L8: visual criterion {criterion.get('id')} targets a login view")

    # L7: test data only (schema pins data_class; fixture must not be production)
    if doc.get("fixture") and re.search(r"(?i)(prod|production|live)", doc["fixture"]):
        problems.append("L7: fixture must be synthetic test data")

    # L6: a change that touches validation needs a negative/boundary criterion
    if change_context and change_context.get("validation_change") and expected:
        if not any(_negative(criterion) for criterion in expected):
            problems.append("L6: a validation change needs a negative or boundary criterion")
    return problems


def check_supported(doc, path="<scenario>", spec=None, change_context: dict | None = None) -> None:
    """The one gate that approve, verify and the generator all call."""
    validate_scenario(doc, path, load_schema())
    problems = lint_problems(doc, spec, change_context)
    if problems:
        raise ConfigError(f"{path}: scenario rejected at the gate: " + "; ".join(problems[:6]))


def load_scenario(path, approvals: dict, spec=None) -> dict:
    """Return {doc, hash, path}; unapproved, changed or lint-rejected scenario is exit 5."""
    path = Path(path)
    try:
        raw = path.read_bytes()
        doc = yaml.safe_load(raw)
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"{path}: cannot read scenario: {exc}") from exc
    check_supported(doc, path, spec)

    digest = "sha256:" + hashlib.sha256(raw).hexdigest()
    approved = approvals.get(doc["id"])
    if approved != digest:
        raise ConfigError(
            f"scenario {doc['id']} is not approved: current {digest}, approved {approved}. "
            "Review the scenario and run `varmistin scenarios approve`."
        )
    return {"doc": doc, "hash": digest, "path": path}


def discover_scenarios(scenarios_dir, wanted=None) -> list[Path]:
    directory = Path(scenarios_dir)
    paths = sorted(directory.glob("*.yaml"))
    if not wanted:
        return paths
    selected = []
    for item in wanted:
        candidate = Path(item)
        if not candidate.is_file():
            candidate = directory / f"{item}.yaml"
        if not candidate.is_file():
            raise ConfigError(f"scenario not found: {item}")
        selected.append(candidate)
    return selected


def secret_names(doc: dict) -> set[str]:
    """Names referenced as {{secret:NAME}}; hosts pass only these values to the runner."""
    return set(_SECRET_REF.findall(yaml.safe_dump(doc)))


def substitute(value: str, base_url: str, repo: Path, secrets: dict | None = None) -> str:
    text = (
        value.replace("{{base_url}}", base_url.rstrip("/"))
        .replace("{{repo}}", str(repo))
    )
    for name, secret_value in (secrets or {}).items():
        text = text.replace(f"{{{{secret:{name}}}}}", secret_value)
    return text
