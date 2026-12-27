from pathlib import Path

import pytest
import yaml

from varmistin.config import ConfigError
from varmistin.envconfig import (
    dockerfile_hash,
    env_fingerprint,
    load_env_config,
    lockfile_hashes,
)

BASE = {
    "kind": "docker",
    "mode": "service",
    "machine": "S",
    "image": "node:24-bookworm-slim",
    "setup": ["true"],
    "start": ["npm", "run", "dev"],
    "ready": {"url": "http://app:4321/"},
    "secrets": [],
}


def write_recipe(tmp_path: Path, **env) -> Path:
    environment = {k: v for k, v in dict(BASE, **env).items() if v is not None}
    doc = {"version": 1, "repo": "demo", "environment": environment}
    (tmp_path / ".varmistin.yaml").write_text(yaml.safe_dump(doc))
    return tmp_path


def test_service_recipe_loads_defaults(tmp_path):
    spec = load_env_config(write_recipe(tmp_path))
    assert spec.mode == "service"
    assert spec.machine == "S"
    assert spec.ready_url == "http://app:4321"
    assert spec.ready_timeout_s == 90
    assert spec.scenarios_dir == ".varmistin/scenarios"
    assert spec.setup == ("true",)


def test_setup_is_mandatory(tmp_path):
    environment = {k: v for k, v in BASE.items() if k != "setup"}
    (tmp_path / ".varmistin.yaml").write_text(
        yaml.safe_dump({"version": 1, "repo": "demo", "environment": environment})
    )
    with pytest.raises(ConfigError, match="setup"):
        load_env_config(tmp_path)


def test_unknown_field_is_a_config_error(tmp_path):
    write_recipe(tmp_path, extra_option="nope")
    with pytest.raises(ConfigError, match="extra_option"):
        load_env_config(tmp_path)


def test_service_requires_start_and_ready(tmp_path):
    write_recipe(tmp_path, ready={"url": "http://app:4321/"}, start=None)
    with pytest.raises(ConfigError):
        load_env_config(tmp_path)


def test_command_mode_forbids_start_and_ready(tmp_path):
    write_recipe(tmp_path, mode="command", start=None, ready=None)
    assert load_env_config(tmp_path).mode == "command"
    write_recipe(tmp_path, mode="command")
    with pytest.raises(ConfigError):
        load_env_config(tmp_path)


def test_secret_names_must_be_test_prefixed(tmp_path):
    write_recipe(tmp_path, secrets=["PROD_PASSWORD"])
    with pytest.raises(ConfigError, match="secrets"):
        load_env_config(tmp_path)


def test_ready_url_must_be_internal_http(tmp_path):
    write_recipe(tmp_path, ready={"url": "https://shop.example.com/"})
    with pytest.raises(ConfigError, match="ready.url"):
        load_env_config(tmp_path)


def test_missing_recipe_is_a_config_error(tmp_path):
    with pytest.raises(ConfigError, match="recipe missing"):
        load_env_config(tmp_path)


def test_fingerprint_changes_when_lockfile_changes(tmp_path):
    spec = load_env_config(write_recipe(tmp_path))
    lock = tmp_path / "package-lock.json"
    lock.write_text('{"lockfileVersion": 3}')
    first = env_fingerprint(spec, lockfile_hashes(tmp_path), None, dockerfile_hash(spec, tmp_path))
    assert lockfile_hashes(tmp_path)["package-lock.json"]
    lock.write_text('{"lockfileVersion": 3, "packages": {"a": 1}}')
    second = env_fingerprint(spec, lockfile_hashes(tmp_path), None,
                            dockerfile_hash(spec, tmp_path))
    assert first != second


def test_lockfile_hashes_skip_vendor_directories(tmp_path):
    (tmp_path / "node_modules").mkdir()
    (tmp_path / "node_modules" / "package-lock.json").write_text("{}")
    (tmp_path / "requirements.txt").write_text("fastapi\n")
    assert lockfile_hashes(tmp_path) == {
        "requirements.txt": lockfile_hashes(tmp_path)["requirements.txt"]
    }


def test_workspace_package_source_changes_the_fingerprint(tmp_path):
    (tmp_path / "pnpm-workspace.yaml").write_text("packages:\n  - packages/*\n")
    package = tmp_path / "packages" / "shared"
    (package / "src").mkdir(parents=True)
    (package / "package.json").write_text('{"name": "@demo/shared"}')
    source = package / "src" / "index.ts"
    source.write_text("export const version = 1\n")
    spec = load_env_config(write_recipe(tmp_path))
    assert "packages/shared/src/index.ts" in lockfile_hashes(tmp_path)
    first = env_fingerprint(spec, lockfile_hashes(tmp_path), None, dockerfile_hash(spec, tmp_path))
    source.write_text("export const version = 2\n")
    second = env_fingerprint(spec, lockfile_hashes(tmp_path), None,
                            dockerfile_hash(spec, tmp_path))
    assert first != second


def test_base_image_digest_participates_in_fingerprint(tmp_path):
    spec = load_env_config(write_recipe(tmp_path))
    locks = lockfile_hashes(tmp_path)
    dockerfile = dockerfile_hash(spec, tmp_path)
    assert env_fingerprint(spec, locks, "sha256:aaa", dockerfile) != env_fingerprint(
        spec, locks, "sha256:bbb", dockerfile
    )
