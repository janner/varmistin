"""`.varmistin.yaml` recipe loading, lockfile hashing and environment fingerprint.

Design 13 §1 and §3: unknown field is a config error (exit 5), `setup` is mandatory,
and the fingerprint covers the environment block, lockfiles, Dockerfile and base image
digest but never secret values.
"""

from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path

import yaml
from jsonschema import Draft202012Validator

from .config import ConfigError

CONFIG_NAME = ".varmistin.yaml"
_SCHEMA_PATH = Path(__file__).resolve().parent / "schema" / "env.v1.json"
_SKIP_DIRS = {
    ".git",
    "node_modules",
    ".venv",
    "venv",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    "dist",
    ".astro",
}
LOCKFILE_NAMES = frozenset(
    {
        "package-lock.json",
        "pnpm-lock.yaml",
        "yarn.lock",
        "bun.lock",
        "bun.lockb",
        "uv.lock",
        "poetry.lock",
        "Pipfile.lock",
        "requirements.txt",
        "pyproject.toml",
    }
)


@dataclass(frozen=True)
class EnvSpec:
    repo: str
    mode: str
    machine: str
    image: str
    setup: tuple[str, ...]
    dockerfile: str | None
    start: tuple[str, ...]
    ready_url: str | None
    ready_timeout_s: int
    services: tuple[dict, ...]
    secrets: tuple[str, ...]
    fixtures: dict | None
    limits: dict
    tmpfs: tuple[str, ...]
    env: dict[str, str]
    scenarios_dir: str
    raw: dict


def config_path(repo: Path) -> Path:
    return Path(repo) / CONFIG_NAME


def load_env_config(repo: Path) -> EnvSpec:
    path = config_path(repo)
    if not path.is_file():
        raise ConfigError(f"environment recipe missing: {path} (see design 13 §1)")
    try:
        doc = yaml.safe_load(path.read_text())
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"{path}: cannot read recipe: {exc}") from exc
    if not isinstance(doc, dict):
        raise ConfigError(f"{path}: recipe must be a mapping")
    if doc.get("version") != 1:
        raise ConfigError(f"{path}: unsupported recipe version {doc.get('version')!r}")
    schema = json.loads(_SCHEMA_PATH.read_text())
    errors = sorted(Draft202012Validator(schema).iter_errors(doc), key=str)
    if errors:
        first = errors[0]
        location = "/".join(str(p) for p in first.absolute_path) or "<root>"
        raise ConfigError(f"{path}: invalid recipe at {location}: {first.message}")

    env = doc["environment"]
    if env["image"].startswith("127.0.0.1"):
        raise ConfigError(f"{path}: base image must be a registry reference")
    ready = env.get("ready")
    ready_url = ready["url"].rstrip("/") if ready else None
    if ready_url and not ready_url.startswith("http://"):
        raise ConfigError(f"{path}: ready.url must be an internal http:// URL")
    return EnvSpec(
        repo=doc["repo"],
        mode=env["mode"],
        machine=env["machine"],
        image=env["image"],
        setup=tuple(env["setup"]),
        dockerfile=(env.get("build") or {}).get("dockerfile"),
        start=tuple(env.get("start") or ()),
        ready_url=ready_url,
        ready_timeout_s=ready.get("timeout_s", 90) if ready else 90,
        services=tuple(env.get("services") or ()),
        secrets=tuple(env.get("secrets") or ()),
        fixtures=env.get("fixtures"),
        limits=dict(env.get("limits") or {}),
        tmpfs=tuple(env.get("tmpfs") or ()),
        env=dict(env.get("env") or {}),
        scenarios_dir=doc.get("scenarios_dir") or ".varmistin/scenarios",
        raw=doc,
    )


def _workspace_patterns(repo: Path) -> list[str]:
    patterns: list[str] = []
    workspace_file = repo / "pnpm-workspace.yaml"
    if workspace_file.is_file():
        try:
            doc = yaml.safe_load(workspace_file.read_text()) or {}
        except yaml.YAMLError:
            doc = {}
        patterns += [p for p in doc.get("packages") or [] if isinstance(p, str)]
    package_file = repo / "package.json"
    if package_file.is_file():
        try:
            doc = json.loads(package_file.read_text())
        except (OSError, json.JSONDecodeError):
            doc = {}
        workspaces = doc.get("workspaces")
        if isinstance(workspaces, list):
            patterns += [p for p in workspaces if isinstance(p, str)]
        elif isinstance(workspaces, dict):
            patterns += [p for p in workspaces.get("packages") or [] if isinstance(p, str)]
    return [p for p in patterns if not p.startswith("!")]


def _workspace_hashes(repo: Path) -> dict[str, str]:
    """Workspace package sources are copied into /deps at build time; hash them too."""
    patterns = _workspace_patterns(repo)
    if not patterns:
        return {}
    hashes: dict[str, str] = {}
    for name in ("pnpm-workspace.yaml", "package.json"):
        path = repo / name
        if path.is_file():
            hashes[name] = hashlib.sha256(path.read_bytes()).hexdigest()
    for pattern in patterns:
        for package_dir in sorted(repo.glob(pattern)):
            if not package_dir.is_dir() or package_dir == repo:
                continue
            if not (package_dir / "package.json").is_file():
                continue
            for dirpath, dirnames, filenames in os.walk(package_dir):
                dirnames[:] = sorted(
                    d for d in dirnames if d not in _SKIP_DIRS and not d.startswith(".")
                )
                for filename in sorted(filenames):
                    path = Path(dirpath) / filename
                    if path.is_symlink():
                        continue
                    rel = path.relative_to(repo).as_posix()
                    hashes[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    return hashes


def lockfile_hashes(repo: Path) -> dict[str, str]:
    """sha256 of lockfiles, dependency manifests and workspace package sources."""
    hashes: dict[str, str] = {}
    for dirpath, dirnames, filenames in os.walk(repo):
        dirnames[:] = sorted(d for d in dirnames if d not in _SKIP_DIRS and not d.startswith("."))
        for name in sorted(filenames):
            if name not in LOCKFILE_NAMES:
                continue
            path = Path(dirpath) / name
            rel = path.relative_to(repo).as_posix()
            hashes[rel] = hashlib.sha256(path.read_bytes()).hexdigest()
    hashes.update(_workspace_hashes(repo))
    return hashes


def dockerfile_hash(spec: EnvSpec, repo: Path) -> str:
    if not spec.dockerfile:
        return "generated-v1"
    path = Path(repo) / spec.dockerfile
    if not path.is_file():
        raise ConfigError(f"dockerfile missing: {path}")
    return hashlib.sha256(path.read_bytes()).hexdigest()


def env_fingerprint(spec: EnvSpec, locks: dict[str, str], base_digest: str | None,
                    dockerfile_digest: str) -> str:
    payload = {
        "version": 1,
        "repo": spec.repo,
        "environment": spec.raw["environment"],
        "lockfiles": locks,
        "base_image": base_digest or "unpinned",
        "dockerfile": dockerfile_digest,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()
