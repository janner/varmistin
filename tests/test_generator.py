"""Generator: JSON schema, lint gate, check round, proposed scenarios (design 12 §2)."""

import json

import yaml

from varmistin.generator import (
    _dedupe,
    base_gate,
    case_problems,
    expected_hits,
    generate,
    load_proposed,
    page_problems,
    route_problems,
    value_problems,
    write_proposed,
)
from varmistin.llm_client import LLMError

README_TEXT = (
    "# Demo shop\n\nCanvas tote $100.00, Field notebook $25.00. SAVE20 is $20.00 off on the\n"
    "tote only, express shipping $5.00. `SAVE20` is the coupon code.\n")
STORE_TEXT = (
    "export const PRODUCTS = [{ id: 'canvas-tote', name: 'Canvas tote', price_cents: 10000 }];\n"
    "export const COUPON_CODE = 'SAVE20';\nexport const DISCOUNT_CENTS = 2000;\n"
    "export const EXPRESS_SHIPPING_CENTS = 500;\n"
    "export const SEED_ORDERS = [{ id: 'O-1001', total_cents: 8000 }];\n")
FACTS = [{"path": "demo/README.md", "text": README_TEXT},
         {"path": "demo/src/scripts/store.js", "text": STORE_TEXT}]

CHANGE_MAP = {
    "repo": "demo",
    "revision": {"head": "abc123", "dirty": True, "patch_sha256": "sha256:x", "branch": "main"},
    "changed_files": [{"path": "src/scripts/shop.js", "status": "M", "symbols": ["initCart"]}],
    "symbols": ["initCart"],
    "routes": ["/cart"],
    "target_route": "/cart",
    "related_pages": [{"path": "src/pages/cart.astro", "imports": "shop.js",
                       "head": ("<div role=\"status\" aria-label=\"Order total\"></div>\n"
                                "<div role=\"status\" aria-label=\"Coupon error\"></div>\n"
                                "<div role=\"status\" aria-label=\"Simulated charge\"></div>\n"
                                "<button id=\"checkout\">Complete checkout</button>")}],
    "sources": [{"path": "demo/src/scripts/store.js", "head": STORE_TEXT}],
    "entrypoints": [],
    "tests": [],
    "docs": [{"path": "demo/README.md", "scope": "project", "head": README_TEXT}],
    "driver": "browser",
    "driver_reason": "browser code changed",
    "material": True,
    "validation_change": False,
    "diff": "- const charge_cents = total_cents;\n+ const charge_cents = subtotal;\n",
}


class Spec:
    mode = "service"
    ready_url = "http://app:4321/"
    secrets = ()


def scenario(steps=3, scenario_id="checkout-charge"):
    return {
        "version": 1,
        "id": scenario_id,
        "title": "Charge matches the discounted total",
        "goal": "Checkout with SAVE20 records the discounted charge",
        "driver": "browser",
        "steps": [
            {"action": "goto", "url": "{{base_url}}/product/canvas-tote"},
            {"action": "click", "role": "button", "name": "Add to cart"},
            {"action": "goto", "url": "{{base_url}}/cart"},
            {"action": "fill", "label": "Coupon code", "value": "SAVE20"},
            {"action": "click", "role": "button", "name": "Complete checkout"},
            {"action": "reload"},
        ][:steps],
        "expected": [{"id": "E1", "ears": "WHEN checkout completes THEN the charge SHALL be $80.00",
                      "check": {"kind": "assertion", "role": "status",
                                "name": "Simulated charge", "matcher": "have_text",
                                "expected": "$80.00"}}],
        "data_class": "test",
    }


class FakeClient:
    def __init__(self, contents):
        self.contents = list(contents)
        self.purposes = []

    def complete(self, purpose, messages, **kwargs):
        self.purposes.append(purpose)
        item = self.contents.pop(0)
        if isinstance(item, Exception):
            raise item
        return {"content": item, "usage": {}, "model": "fake"}


def test_malformed_model_output_is_retried_once():
    """A truncated/non-JSON answer is a failed attempt, not a coverage miss (design 12 §2)."""
    client = FakeClient([LLMError("model output is not JSON"), {"scenarios": [scenario()]},
                         {"corrections": []}])
    result = generate(CHANGE_MAP, Spec(), [], client)
    assert [doc["id"] for doc in result["scenarios"]] == ["checkout-charge"]
    assert client.purposes == ["generate", "generate_retry", "check"]
    assert result["calls"] == 3  # the failed attempt, its retry, and the check round


def test_failed_check_keeps_the_first_round_acceptance():
    """A truncated check answer must not throw away proposals the gate already accepted."""
    bad = scenario(steps=2, scenario_id="checkout-charge-broken")
    client = FakeClient([{"scenarios": [scenario(), bad]},
                         LLMError("model output is not JSON")])
    result = generate(CHANGE_MAP, Spec(), [], client)
    assert [doc["id"] for doc in result["scenarios"]] == ["checkout-charge"]
    assert result["rejected"][0]["id"] == "checkout-charge-broken"
    assert "check round failed" in result["error"]
    assert result["calls"] == 2


def test_material_diff_generates_a_gated_scenario():
    client = FakeClient([{"scenarios": [scenario()]}, {"corrections": []}])
    result = generate(CHANGE_MAP, Spec(), [], client)
    assert [doc["id"] for doc in result["scenarios"]] == ["checkout-charge"]
    assert result["rejected"] == []
    assert result["calls"] == 2
    assert client.purposes == ["generate", "check"]
    doc = result["scenarios"][0]
    # The expectation is bound to the changed file and to the module it was read from.
    assert doc["source"]["type"] == "repo"
    assert doc["source"]["revision"] == "abc123"
    assert "src/scripts/shop.js" in doc["source"]["files"]
    assert "demo/src/scripts/store.js" in doc["source"]["files"]


def test_one_check_round_fixes_a_rejected_scenario():
    client = FakeClient([
        {"scenarios": [scenario(steps=2)]},
        {"scenarios": [scenario()], "corrections": []},
    ])
    result = generate(CHANGE_MAP, Spec(), [], client)
    assert [doc["id"] for doc in result["scenarios"]] == ["checkout-charge"]
    assert client.purposes == ["generate", "check"]
    assert result["calls"] == 2


def test_second_rejection_drops_the_scenario():
    client = FakeClient([
        {"scenarios": [scenario(steps=2)]},
        {"scenarios": [scenario(steps=2)]},
    ])
    result = generate(CHANGE_MAP, Spec(), [], client)
    assert result["scenarios"] == []
    assert result["rejected"][0]["problems"]
    assert any("L3" in problem for problem in result["rejected"][0]["problems"])


def test_existing_scenario_id_is_rejected():
    client = FakeClient([{"scenarios": [scenario()]}, {"corrections": []}])
    result = generate(CHANGE_MAP, Spec(), [{"id": "checkout-charge"}], client)
    assert result["scenarios"] == []
    assert "already exists" in " ".join(result["rejected"][0]["problems"])


def test_wrong_driver_is_rejected():
    doc = scenario()
    doc["driver"] = "cli"
    doc["steps"] = [{"action": "run", "argv": ["python", "-m", "x"]},
                    {"action": "run", "argv": ["python", "-m", "y"]},
                    {"action": "run", "argv": ["python", "-m", "z"]}]
    client = FakeClient([{"scenarios": [doc]}, {"corrections": []}])
    result = generate(CHANGE_MAP, Spec(), [], client)
    assert result["scenarios"] == []
    assert any("driver" in problem for problem in result["rejected"][0]["problems"])


def test_page_gate_requires_the_element_on_the_final_page():
    """A criterion read `[aria-label="Cart"]` on /cart; that element is on the product page."""
    doc = scenario()
    doc["expected"].append({"id": "E2", "ears": "WHEN the cart is shown THEN it SHALL show items",
                            "check": {"kind": "assertion", "role": "status", "name": "Cart",
                                      "matcher": "have_text", "expected": "1 item"}})
    problems = page_problems(doc, CHANGE_MAP)
    assert problems and "not on /cart" in problems[0]
    assert page_problems(scenario(), CHANGE_MAP) == []


def test_case_gate_blocks_a_rejection_of_a_case_variant():
    """b03: the clean code uppercases the code, so `save20` is accepted, not rejected."""
    change_map = dict(CHANGE_MAP, diff="-  const code = String(raw).trim().toUpperCase();\n")
    doc = scenario(steps=6)
    doc["steps"][3] = {"action": "fill", "label": "Coupon code", "value": "save20"}
    doc["expected"] = [{"id": "E1", "ears": "WHEN save20 is applied THEN it SHALL be refused",
                        "check": {"kind": "assertion", "role": "status", "name": "Coupon error",
                                  "matcher": "have_text", "expected": "Invalid coupon"}}]
    assert "accepted, not rejected" in case_problems(doc, change_map)[0]
    doc["expected"][0]["check"]["expected"] = "-$20.00"
    assert case_problems(doc, change_map) == []
    assert case_problems(doc, CHANGE_MAP) == []          # no case normalisation in the diff


def test_repeated_criterion_is_dropped_not_the_scenario():
    """b06: the same check twice dropped a scenario that proved the authorization bug."""
    doc = scenario()
    doc["expected"].append(dict(doc["expected"][0], id="E2"))
    docs, dropped = _dedupe([doc])
    assert [criterion["id"] for criterion in docs[0]["expected"]] == ["E1"]
    assert dropped == [{"id": "checkout-charge", "dropped": ["E2"]}]


def test_route_gate_requires_the_page_that_renders_the_change():
    """v1's b09 asserted the cart total and never opened /order, so it passed the bug."""
    doc = scenario()
    doc["steps"][2] = {"action": "goto", "url": "{{base_url}}/"}
    assert "no goto step opens /cart" in route_problems(doc, CHANGE_MAP)[0]
    assert route_problems(scenario(), CHANGE_MAP) == []
    assert route_problems(doc, dict(CHANGE_MAP, target_route=None)) == []


def test_money_must_be_derivable_from_the_repo():
    def charge(amount):
        return {"id": "E2", "check": {"kind": "assertion", "role": "status",
                                      "name": "Simulated charge", "expected": amount}}

    assert value_problems(charge("$85.00"), FACTS) == []          # 80.00 + 5.00 shipping
    assert value_problems(charge("$80.00"), FACTS) == []
    invented = value_problems(charge("$115.00"), FACTS)           # v1 invented this total
    assert invented and "not derivable" in invented[0]


def test_text_must_match_the_repo_word_for_word():
    def text(expected):
        return {"id": "E1", "check": {"kind": "assertion", "role": "status",
                                      "name": "Line item", "expected": expected}}

    assert value_problems(text("Canvas tote"), FACTS) == []
    assert "missing 'Tote'" in value_problems(text("Canvas Tote"), FACTS)[0]
    assert value_problems(text("Coupon not eligible for these items"), FACTS)  # not in facts


def test_discount_renders_as_negative_money():
    def discount(expected):
        return {"id": "E1", "check": {"kind": "assertion", "role": "status",
                                      "name": "Discount", "expected": expected}}

    assert value_problems(discount("-$20.00"), FACTS) == []
    assert value_problems(discount("$0.00"), FACTS) == []
    assert "negative money" in value_problems(discount("$20.00"), FACTS)[0]


def test_expected_hits_names_the_file_the_value_came_from():
    assert expected_hits("$85.00", FACTS) == ["demo/src/scripts/store.js"]
    assert "demo/README.md" in expected_hits("express shipping $5.00", FACTS)


def test_check_round_applies_a_quoted_correction():
    client = FakeClient([
        {"scenarios": [scenario()]},
        {"corrections": [{
            "scenario": "checkout-charge", "criterion": "E1", "expected": "$5.00",
            "source": "demo/README.md", "quote": "express shipping $5.00",
            "reason": "the charge asserted the fee as the total"}]},
    ])
    result = generate(CHANGE_MAP, Spec(), [], client)
    assert result["scenarios"][0]["expected"][0]["check"]["expected"] == "$5.00"
    assert result["corrections"] == [{
        "scenario": "checkout-charge", "criterion": "E1", "from": "$80.00", "to": "$5.00",
        "source": "demo/README.md", "quote": "express shipping $5.00"}]


def test_correction_quote_must_state_the_value():
    """v2 lesson: `const subtotal = ...` was offered as the evidence for $85.00."""
    client = FakeClient([
        {"scenarios": [scenario()]},
        {"corrections": [{
            "scenario": "checkout-charge", "criterion": "E1", "expected": "$85.00",
            "source": "demo/src/scripts/store.js",
            "quote": "export const COUPON_CODE = 'SAVE20';", "reason": "shipping"}]},
    ])
    result = generate(CHANGE_MAP, Spec(), [], client)
    assert result["scenarios"][0]["expected"][0]["check"]["expected"] == "$80.00"
    assert result["unbacked"][0]["reason"] == "the quote does not state the corrected value"


def test_check_round_drops_an_invented_quote():
    client = FakeClient([
        {"scenarios": [scenario()]},
        {"corrections": [{
            "scenario": "checkout-charge", "criterion": "E1", "expected": "$115.00",
            "source": "demo/README.md", "quote": "express shipping is $15.00",
            "reason": "shipping"}]},
    ])
    result = generate(CHANGE_MAP, Spec(), [], client)
    assert result["scenarios"][0]["expected"][0]["check"]["expected"] == "$80.00"
    assert result["unbacked"][0]["reason"] == "quote is not a verbatim line of the named source"


def test_non_material_diff_skips_the_llm():
    client = FakeClient([])
    change_map = dict(CHANGE_MAP, material=False, driver_reason="diff only touches docs/CI/build")
    result = generate(change_map, Spec(), [], client)
    assert result["scenarios"] == []
    assert result["skipped"] == "diff only touches docs/CI/build"
    assert client.purposes == []


def test_proposed_scenarios_round_trip_on_disk(tmp_path, monkeypatch):
    doc = scenario()
    paths = write_proposed(tmp_path, [doc])
    assert paths[0].name == "checkout-charge.yaml"
    loaded = load_proposed(tmp_path)
    assert loaded[0]["doc"]["id"] == "checkout-charge"
    assert yaml.safe_load(paths[0].read_text())["driver"] == "browser"


def test_output_schema_embeds_the_scenario_schema():
    from varmistin.generator import output_schema

    schema = output_schema()
    assert "$schema" not in json.dumps(schema["properties"]["scenarios"]["items"])
    assert schema["properties"]["scenarios"]["items"]["properties"]["driver"]["enum"] == [
        "browser", "http", "cli"]


# --- base gate: a criterion that fails on the unmodified tree cannot test the change (v3) ---

def base_result(*rows):
    """The runner's result JSON: one scenario, each row (criterion id, outcome, observed)."""
    return {"scenarios": [{"id": "checkout-charge",
                           "criteria": [{"id": cid, "outcome": outcome, "observed": observed}
                                        for cid, outcome, observed in rows]}]}


def test_base_gate_drops_a_criterion_that_fails_on_the_clean_base():
    """b01: E1 read the cart's Order total while expecting the invoice total ($85.00)."""
    doc = scenario()
    doc["expected"].append({"id": "E2",
                            "ears": "WHEN checkout completes THEN the charge SHALL be $80.00",
                            "check": {"kind": "assertion", "role": "status",
                                      "name": "Simulated charge", "matcher": "have_text",
                                      "expected": "$80.00"}})
    kept, dropped, checked = base_gate([doc], base_result(("E1", "bugs", "$80.00"),
                                                          ("E2", "passed", "$80.00")))
    assert [c["id"] for c in kept[0]["expected"]] == ["E2"]
    assert dropped[0]["criterion"] == "E1" and dropped[0]["observed"] == "$80.00"
    assert "clean base" in dropped[0]["reason"]
    assert {item["criterion"]: item["outcome"] for item in checked} == {"E1": "bugs",
                                                                       "E2": "passed"}


def test_base_gate_keeps_a_criterion_that_passes_on_the_clean_base():
    doc = scenario()
    kept, dropped, checked = base_gate([doc], base_result(("E1", "passed", "$80.00")))
    assert kept == [doc] and dropped == []
    assert checked[0]["outcome"] == "passed"


def test_base_gate_drops_a_scenario_without_a_passing_criterion():
    """b06: every criterion was a listitem locator that never matched a row."""
    kept, dropped, _ = base_gate([scenario()], base_result(("E1", "bugs", None)))
    assert kept == []
    assert dropped[-1]["criterion"] is None
    assert "no criterion" in dropped[-1]["reason"]


def test_base_gate_treats_a_missing_base_result_as_not_passed():
    """No evidence of a pass is not a pass; an infra gap must not become a frozen criterion."""
    kept, dropped, _ = base_gate([scenario()], None)
    assert kept == [] and dropped[0]["outcome"] is None


def test_generate_runs_the_base_gate_once_on_the_frozen_set():
    seen = []

    def base_check(docs):
        seen.append([doc["id"] for doc in docs])
        return base_result(("E1", "passed", "$80.00"))

    client = FakeClient([{"scenarios": [scenario()]}, {"corrections": []}])
    result = generate(CHANGE_MAP, Spec(), [], client, base_check=base_check)
    assert [doc["id"] for doc in result["scenarios"]] == ["checkout-charge"]
    assert result["base"][0]["phase"] == "after-check" and result["base"][0]["dropped"] == []
    assert len(seen) == 1


def test_base_failure_is_dropped_and_an_unbacked_correction_does_not_rescue_it():
    """A correction without a quoted source is not evidence: the criterion stays dropped."""
    client = FakeClient([
        {"scenarios": [scenario()]},
        {"corrections": [{"scenario": "checkout-charge", "criterion": "E1",
                          "expected": "$80.00", "reason": "the total is right"}]},
    ])
    calls = []

    def base_check(docs):
        calls.append(len(docs))
        return base_result(("E1", "bugs", "$100.00"))

    result = generate(CHANGE_MAP, Spec(), [], client, base_check=base_check)
    assert result["scenarios"] == []                 # no criterion survived the clean base
    assert result["unbacked"][0]["reason"] == "source '' is not a repo fact"
    assert result["base"][-1]["phase"] == "after-check"
    assert result["base"][-1]["dropped"][-1]["criterion"] is None
    assert len(calls) == 1
