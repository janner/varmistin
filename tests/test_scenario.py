import json
from pathlib import Path

import pytest
import yaml

from varmistin.config import ConfigError
from varmistin.scenario import (
    check_supported,
    load_scenario,
    load_schema,
    scenario_hash,
    validate_scenario,
    write_approvals,
)

VALID = {
    "version": 1,
    "id": "demo",
    "title": "Demo",
    "goal": "Check a value",
    "driver": "browser",
    "steps": [
        {"action": "goto", "url": "{{base_url}}/"},
        {"action": "click", "role": "button", "name": "Apply"},
        {"action": "reload"},
    ],
    "expected": [
        {
            "id": "E1",
            "ears": "WHEN the coupon is applied THEN the total SHALL be $80.00",
            "check": {
                "kind": "assertion",
                "role": "status",
                "name": "Order total",
                "matcher": "have_text",
                "expected": "$80.00",
            },
        }
    ],
    "data_class": "test",
}


def write_scenario(directory: Path, doc: dict) -> Path:
    path = directory / "demo.yaml"
    path.write_text(yaml.safe_dump(doc, sort_keys=False))
    return path


def test_schema_accepts_valid_scenario(tmp_path):
    validate_scenario(VALID, tmp_path / "demo.yaml", load_schema())


def test_schema_comes_from_the_package_not_the_target_repo():
    # phase-1 fix 1: a non-editable install must not need <repo>/schema
    assert load_schema()["properties"]["driver"]["enum"] == ["browser", "http", "cli"]


def test_unknown_top_level_field_is_rejected(tmp_path):
    doc = dict(VALID, surprise=True)
    with pytest.raises(ConfigError):
        validate_scenario(doc, tmp_path / "demo.yaml", load_schema())


def test_unknown_version_is_rejected(tmp_path):
    doc = dict(VALID, version=2)
    with pytest.raises(ConfigError):
        validate_scenario(doc, tmp_path / "demo.yaml", load_schema())


def test_hash_is_stable_and_changes_with_content(tmp_path):
    path = write_scenario(tmp_path, VALID)
    first = scenario_hash(path)
    assert first == scenario_hash(path)
    doc = dict(VALID, title="Changed")
    write_scenario(tmp_path, doc)
    assert scenario_hash(path) != first


def test_invariant_3_changed_scenario_without_approval_is_a_config_error(tmp_path):
    path = write_scenario(tmp_path, VALID)
    approvals = {VALID["id"]: scenario_hash(path)}
    loaded = load_scenario(path, approvals)
    assert loaded["hash"] == scenario_hash(path)

    write_scenario(tmp_path, dict(VALID, goal="Changed goal"))
    with pytest.raises(ConfigError, match="not approved"):
        load_scenario(path, approvals)


def test_unapproved_scenario_is_a_config_error(tmp_path):
    path = write_scenario(tmp_path, VALID)
    with pytest.raises(ConfigError, match="not approved"):
        load_scenario(path, {})


def test_visual_check_with_rubric_is_gate_accepted(tmp_path):
    doc = json.loads(json.dumps(VALID))
    doc["expected"][0]["check"] = {"kind": "visual", "rubric": "Total still shows $80.00"}
    check_supported(doc, tmp_path / "demo.yaml")


def test_visual_check_without_rubric_is_rejected(tmp_path):
    doc = json.loads(json.dumps(VALID))
    doc["expected"][0]["check"] = {"kind": "visual"}
    with pytest.raises(ConfigError, match="rubric"):
        check_supported(doc, tmp_path / "demo.yaml")


def test_write_approvals_round_trips(tmp_path):
    path = tmp_path / "approved.json"
    write_approvals(path, {"b": "sha256:2", "a": "sha256:1"})
    assert json.loads(path.read_text()) == {"a": "sha256:1", "b": "sha256:2"}


@pytest.mark.parametrize("matcher", ["have_text", "contain_text", "be_visible", "have_value"])
def test_all_phase0_matchers_are_accepted(tmp_path, matcher):
    doc = json.loads(json.dumps(VALID))
    doc["expected"][0]["check"]["matcher"] = matcher
    path = write_scenario(tmp_path, doc)
    loaded = load_scenario(path, {VALID["id"]: scenario_hash(path)})
    assert loaded["doc"]["expected"][0]["check"]["matcher"] == matcher
