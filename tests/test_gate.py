"""One gate for approve and verify (phase-0/1 verdict fix 1) + the schema migration (fix 2)."""

import json

import pytest
import yaml

from varmistin.cli import main
from varmistin.config import ConfigError
from varmistin.scenario import check_supported, load_schema

BROWSER = {
    "version": 1,
    "id": "gate-demo",
    "title": "Gate",
    "goal": "Check the gate rejects broken scenarios",
    "driver": "browser",
    "steps": [
        {"action": "goto", "url": "{{base_url}}/cart"},
        {"action": "click", "role": "button", "name": "Apply"},
        {"action": "reload"},
    ],
    "expected": [{"id": "E1", "ears": "WHEN applied THEN total SHALL be $80.00",
                  "check": {"kind": "assertion", "role": "status", "name": "Order total",
                            "matcher": "have_text", "expected": "$80.00"}}],
    "data_class": "test",
}


def variant(**changes) -> dict:
    doc = json.loads(json.dumps(BROWSER))
    doc.update(changes)
    return doc


def test_valid_browser_scenario_passes():
    check_supported(variant())


@pytest.mark.parametrize("doc, message", [
    (variant(driver="http"), "cannot run with driver http"),
    (variant(expected=[{"id": "E1", "ears": "WHEN x THEN y SHALL z",
                        "check": {"kind": "visual"}}]), "rubric"),
    (variant(expected=[{"id": "E1", "ears": "WHEN x THEN y SHALL z",
                        "check": {"kind": "assertion", "role": "status",
                                  "matcher": "have_text"}}]), "needs expected"),
    (variant(steps=[{"action": "goto", "url": "https://example.com/"},
                    {"action": "reload"}, {"action": "reload"}]), "url must start"),
    (variant(steps=[{"action": "goto", "url": "{{base_url}}/"},
                    {"action": "click"}, {"action": "reload"}]), "click needs"),
], ids=["wrong-check-kind-for-driver", "visual-without-rubric", "assertion-without-expected",
        "absolute-url", "click-without-locator"])
def test_the_five_verdict_cases_are_rejected(doc, message):
    with pytest.raises(ConfigError, match=message):
        check_supported(doc)


def test_cli_example_from_design_11_is_supported():
    doc = {
        "version": 1,
        "id": "demo-weekly-export",
        "title": "Weekly export writes one CSV per day",
        "goal": "Running the export produces the expected CSV rows.",
        "driver": "cli",
        "steps": [{"action": "run", "argv": ["python", "-m", "demo.export",
                                             "--week", "2026-W51"],
                   "cwd": "{{repo}}", "save_as": "export"}],
        "expected": [
            {"id": "E1", "ears": "WHEN export runs THEN it SHALL exit 0",
             "check": {"kind": "exit", "expected": 0}},
            {"id": "E2", "ears": "WHEN export runs THEN it SHALL write exactly 7 rows",
             "check": {"kind": "file", "path": "out/2026-W51.csv",
                       "matcher": "csv_rows", "expected": 7}},
        ],
    }
    # schema allows 1 step; the lint floor is 3 only for generated/browser journeys
    assert len(doc["steps"]) == 1
    check_supported(doc)


def test_http_scenario_is_supported():
    doc = {
        "version": 1,
        "id": "orders-api",
        "title": "Order API",
        "goal": "The API records the discounted charge",
        "driver": "http",
        "steps": [
            {"action": "request", "method": "POST", "path": "/api/orders",
             "json": {"coupon": "SAVE20"}, "save_as": "order"},
            {"action": "request", "method": "GET", "path": "/api/orders/1"},
            {"action": "request", "method": "GET", "path": "/api/health"},
        ],
        "expected": [
            {"id": "E1", "ears": "WHEN the order is created THEN it SHALL answer 201",
             "check": {"kind": "http", "step": 1, "status": 201}},
            {"id": "E2", "ears": "WHEN read back THEN the charge SHALL be 8000",
             "check": {"kind": "http", "method": "GET", "path": "/api/orders/1",
                       "json_path": "charge_cents", "expected": 8000}},
        ],
    }
    check_supported(doc)


def test_secret_values_never_go_plaintext():
    doc = variant(steps=[{"action": "goto", "url": "{{base_url}}/login"},
                         {"action": "fill", "label": "Password", "value": "hunter2hunter2"},
                         {"action": "click", "role": "button", "name": "Sign in"}])
    with pytest.raises(ConfigError, match="plaintext secret|mask_selectors"):
        check_supported(doc)


def test_secret_placeholder_requires_declaration_and_mask():
    doc = variant(steps=[{"action": "goto", "url": "{{base_url}}/login"},
                         {"action": "fill", "label": "Password", "value": "{{secret:TEST_LOGIN}}"},
                         {"action": "click", "role": "button", "name": "Sign in"}])
    with pytest.raises(ConfigError, match="undeclared|mask_selectors"):
        check_supported(doc)

    class Spec:
        secrets = ("TEST_LOGIN",)

    doc["mask_selectors"] = ["#password"]
    check_supported(doc, spec=Spec)


def test_validation_change_needs_a_negative_criterion():
    doc = variant()
    with pytest.raises(ConfigError, match="L6"):
        check_supported(doc, change_context={"validation_change": True})
    doc["expected"].append(
        {"id": "E2", "ears": "WHEN the code is invalid THEN it SHALL be rejected",
         "check": {"kind": "assertion", "role": "status",
                   "name": "Coupon error", "matcher": "contain_text",
                   "expected": "Invalid coupon"}})
    check_supported(doc, change_context={"validation_change": True})


@pytest.mark.parametrize("expected", ["Coupon not eligible for these items", "Name is required"])
def test_boundary_wording_counts_as_a_negative_criterion(expected):
    """A rejection phrased in the app's words ("not eligible", "required") is a boundary test."""
    doc = variant()
    doc["expected"].append(
        {"id": "E2", "ears": "WHEN the input is at the boundary THEN it SHALL be refused",
         "check": {"kind": "assertion", "role": "status", "name": "Coupon error",
                   "matcher": "have_text", "expected": expected}})
    check_supported(doc, change_context={"validation_change": True})


def test_lint_rules_are_reported_by_number():
    doc = variant(steps=[{"action": "goto", "url": "{{base_url}}/"}])
    with pytest.raises(ConfigError, match="L3"):
        check_supported(doc)


def test_production_fixture_is_rejected():
    doc = dict(variant(), fixture="prod-orders")
    with pytest.raises(ConfigError, match="L7"):
        check_supported(doc)


def test_approve_and_verify_use_the_same_gate(tmp_path):
    """The verdict's proof: `scenarios approve` must not accept what verify rejects."""
    repo = tmp_path / "repo"
    (repo / ".varmistin" / "scenarios").mkdir(parents=True)
    (repo / ".varmistin.yaml").write_text(yaml.safe_dump({
        "version": 1, "repo": "gate-demo",
        "environment": {"kind": "docker", "mode": "service", "machine": "S",
                        "image": "node:24-bookworm-slim", "setup": ["true"],
                        "start": ["npm", "run", "dev"],
                        "ready": {"url": "http://app:4321/"}, "secrets": []},
    }))
    broken = variant(steps=[{"action": "goto", "url": "https://example.com/"},
                            {"action": "reload"}, {"action": "reload"}])
    path = repo / ".varmistin" / "scenarios" / "gate-demo.yaml"
    path.write_text(yaml.safe_dump(broken))
    assert main(["scenarios", "approve", "--repo", str(repo)]) == 5
    assert (repo / ".varmistin" / "approved.json").exists() is False

    path.write_text(yaml.safe_dump(BROWSER))
    assert main(["scenarios", "approve", "--repo", str(repo)]) == 0
    approvals = json.loads((repo / ".varmistin" / "approved.json").read_text())
    assert approvals["gate-demo"].startswith("sha256:")


def test_schema_path_does_not_depend_on_the_target_repo(tmp_path, monkeypatch):
    # load_schema takes no repo: the canonical file ships in the package.
    monkeypatch.chdir(tmp_path)
    assert load_schema()["title"] == "Varmistin scenario v1"
    check_supported(BROWSER)
