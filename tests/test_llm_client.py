"""LLM gate: prices, audit log and per-run/monthly budgets (design 12 §6, research 04 §5)."""

import json
import os
from datetime import UTC, datetime

import pytest

from varmistin.llm_client import (
    DEFAULT_MODEL,
    Budget,
    BudgetExceeded,
    LLMClient,
    LLMError,
    cost,
    month_spend,
)


def fake_response(content="{\"ok\": true}", prompt=100, completion=50):
    return {
        "choices": [{"message": {"content": content}}],
        "usage": {"prompt_tokens": prompt, "completion_tokens": completion},
        "provider": "fake-provider",
    }


def make_client(tmp_path, transport=None, **kwargs):
    calls = []
    responder = transport or (lambda body: fake_response())

    def wrapped(body):
        calls.append(body)
        return responder(body)

    client = LLMClient(tmp_path, "r-test", transport=wrapped, **kwargs)
    return client, calls


def test_cost_comes_from_the_dated_price_table():
    priced = cost(DEFAULT_MODEL, 1_000_000, 1_000_000)
    assert priced["usd"] == pytest.approx(0.12)
    assert priced["eur"] == pytest.approx(0.12 * 0.92)
    assert priced["price_as_of"] == "2026-12-23"


def test_unknown_model_refuses_before_any_call(tmp_path):
    with pytest.raises(LLMError, match="no price row"):
        LLMClient(tmp_path, "r-test", model="unknown/model")


def test_call_updates_usage_and_writes_audit_without_prompt_text(tmp_path):
    client, calls = make_client(tmp_path)
    messages = [{"role": "user", "content": "secret prompt body"}]
    result = client.complete("generate", messages, schema={"type": "object"})
    assert result["content"] == {"ok": True}
    usage = client.usage.as_dict()
    assert usage["llm_calls"] == 1
    assert usage["input_tokens"] == 100 and usage["output_tokens"] == 50
    assert usage["eur"] == pytest.approx(7e-6 * 0.92, rel=1e-6)
    assert calls[0]["provider"] == {"data_collection": "deny", "zdr": True}
    assert calls[0]["response_format"]["type"] == "json_schema"

    audit = tmp_path / "audit.jsonl"
    row = json.loads(audit.read_text().splitlines()[0])
    assert row["purpose"] == "generate"
    assert row["model"] == DEFAULT_MODEL
    assert row["input_tokens"] == 100
    assert row["cost_eur"] > 0
    assert row["prompt_sha256"] and "secret prompt body" not in audit.read_text()
    assert oct(audit.stat().st_mode & 0o777) == "0o600"


def test_invalid_json_is_an_llm_error_and_logged(tmp_path):
    client, _ = make_client(tmp_path, transport=lambda body: fake_response("not json"))
    with pytest.raises(LLMError, match="not JSON"):
        client.complete("generate", [{"role": "user", "content": "x"}])
    row = json.loads((tmp_path / "audit.jsonl").read_text().splitlines()[0])
    assert row["outcome"].startswith("error")


def test_per_run_call_budget_stops_the_next_call(tmp_path):
    client, _ = make_client(tmp_path, budget=Budget(max_calls=1))
    client.complete("generate", [{"role": "user", "content": "x"}])
    with pytest.raises(BudgetExceeded, match="call budget"):
        client.complete("generate", [{"role": "user", "content": "y"}])


def test_per_run_cost_budget_stops_the_next_call(tmp_path):
    client, _ = make_client(tmp_path, budget=Budget(max_eur_per_run=0.000001))
    client.complete("generate", [{"role": "user", "content": "x"}])
    with pytest.raises(BudgetExceeded, match="cost budget"):
        client.complete("generate", [{"role": "user", "content": "y"}])


def test_monthly_budget_reads_the_audit_log(tmp_path):
    month = datetime.now(UTC).strftime("%Y-%m")
    (tmp_path / "audit.jsonl").write_text(json.dumps(
        {"ts": f"{month}-01T00:00:00Z", "cost_eur": 20.0}) + "\n")
    assert month_spend(tmp_path / "audit.jsonl") == 20.0
    client, _ = make_client(tmp_path)
    with pytest.raises(BudgetExceeded, match="monthly"):
        client.complete("generate", [{"role": "user", "content": "x"}])


def test_kill_switch_stops_the_call(tmp_path):
    (tmp_path / "KILL").write_text("")
    client, calls = make_client(tmp_path)
    with pytest.raises(LLMError, match="kill switch"):
        client.complete("generate", [{"role": "user", "content": "x"}])
    assert calls == []


def test_audit_file_is_created_0600(tmp_path):
    client, _ = make_client(tmp_path)
    client.complete("generate", [{"role": "user", "content": "x"}])
    assert oct(os.stat(tmp_path / "audit.jsonl").st_mode & 0o777) == "0o600"
