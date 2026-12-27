"""The one gate for every LLM call: prices, audit log and per-run/monthly budgets.

Design 12 §6, research 04 §4-5. No prompt content is ever written to the audit log.
"""

from __future__ import annotations

import hashlib
import importlib.resources
import json
import os
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import yaml

DEFAULT_MODEL = "deepseek/deepseek-v4.1-flash-1214"
ENDPOINT = "https://openrouter.ai/api/v1/chat/completions"
PROVIDER = "openrouter"


class LLMError(Exception):
    """Generation or judging cannot continue; the caller reports the reason."""


class BudgetExceeded(LLMError):
    """A hard cost/token/call limit stopped the call; remaining results are inconclusive."""


@dataclass
class Budget:
    max_calls: int = 40
    max_input_tokens: int = 200_000
    max_output_tokens: int = 30_000
    max_eur_per_run: float = 1.50
    max_eur_per_month: float = 20.0


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    eur: float = 0.0
    models: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"llm_calls": self.calls, "input_tokens": self.input_tokens,
                "output_tokens": self.output_tokens, "eur": round(self.eur, 8)}


def load_prices() -> dict:
    path = importlib.resources.files("varmistin").joinpath("llm-prices.yaml")
    return yaml.safe_load(path.read_text())


def prices_for(model: str) -> dict:
    prices = load_prices()
    row = (prices.get("models") or {}).get(model)
    if not row:
        raise LLMError(f"no price row for {model} in llm-prices.yaml; cloud call refused")
    return {"input": float(row["input"]), "output": float(row["output"]),
            "vision": bool(row.get("vision")), "usd_eur": float(prices.get("usd_eur", 1.0)),
            "as_of": prices.get("as_of")}


def cost(model: str, input_tokens: int, output_tokens: int) -> dict:
    price = prices_for(model)
    usd = input_tokens / 1e6 * price["input"] + output_tokens / 1e6 * price["output"]
    return {"usd": round(usd, 8), "eur": round(usd * price["usd_eur"], 8),
            "price_as_of": price["as_of"]}


def api_key() -> str | None:
    """Env first, then the Hermes env file; the value is never logged or written."""
    if os.environ.get("OPENROUTER_API_KEY"):
        return os.environ["OPENROUTER_API_KEY"]
    env_file = Path(os.environ.get("VARMISTIN_ENV_FILE", Path.home() / ".hermes" / ".env"))
    if not env_file.is_file():
        return None
    for line in env_file.read_text(errors="replace").splitlines():
        if line.startswith("OPENROUTER_API_KEY="):
            return line.split("=", 1)[1].strip().strip("'\"") or None
    return None


def month_spend(audit_path: Path) -> float:
    month = datetime.now(UTC).strftime("%Y-%m")
    total = 0.0
    if not audit_path.is_file():
        return total
    for line in audit_path.read_text(errors="replace").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if str(row.get("ts", "")).startswith(month):
            total += float(row.get("cost_eur") or 0.0)
    return round(total, 6)


def _post(body: dict) -> dict:
    key = api_key()
    if not key:
        raise LLMError("OPENROUTER_API_KEY is not set; generation needs the cloud model")
    request = urllib.request.Request(
        ENDPOINT, data=json.dumps(body).encode(),
        headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json",
                 "HTTP-Referer": "http://varmistin.local", "X-Title": "varmistin"},
    )
    try:
        with urllib.request.urlopen(request, timeout=180) as response:
            return json.load(response)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode(errors="replace")[:300]
        raise LLMError(f"OpenRouter HTTP {exc.code}: {detail}") from exc
    except (urllib.error.URLError, TimeoutError) as exc:
        raise LLMError(f"OpenRouter unreachable: {exc}") from exc


class LLMClient:
    """Every call passes through `complete`; the audit line has tokens and cost, no prompt."""

    def __init__(self, home: Path, run_id: str, *, model: str = DEFAULT_MODEL,
                 data_class: str = "test", budget: Budget | None = None,
                 transport=None, kill_path: Path | None = None):
        self.home = Path(home)
        self.run_id = run_id
        self.model = model
        self.data_class = data_class
        self.budget = budget or Budget()
        self.usage = Usage()
        self._transport = transport
        self._kill_path = Path(kill_path) if kill_path else self.home / "KILL"
        self.audit_path = self.home / "audit.jsonl"
        prices_for(model)  # fail before the run starts, not after half the calls

    def _check_budget(self) -> None:
        if self._kill_path.exists():
            raise LLMError(f"kill switch present: {self._kill_path}")
        if self.usage.calls >= self.budget.max_calls:
            raise BudgetExceeded(f"per-run call budget {self.budget.max_calls} reached")
        if self.usage.input_tokens + self.usage.output_tokens >= (
                self.budget.max_input_tokens + self.budget.max_output_tokens):
            raise BudgetExceeded("per-run token budget reached")
        if self.usage.eur >= self.budget.max_eur_per_run:
            raise BudgetExceeded(f"per-run cost budget {self.budget.max_eur_per_run} EUR reached")
        spent = month_spend(self.audit_path)
        if spent >= self.budget.max_eur_per_month:
            raise BudgetExceeded(f"monthly cost budget {self.budget.max_eur_per_month} EUR reached")

    def complete(self, purpose: str, messages: list[dict], *, schema: dict | None = None,
                 max_tokens: int = 4000, temperature: float = 0.2) -> dict:
        self._check_budget()
        body = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "provider": {"data_collection": "deny", "zdr": True},
            # 1214 is a reasoning model: without this it spends the whole max_tokens on
            # reasoning and returns empty content (measured 23.12.2026).
            "reasoning": {"enabled": False},
        }
        if schema:
            body["response_format"] = {"type": "json_schema",
                                       "json_schema": {"name": "varmistin", "schema": schema}}
        prompt_sha = hashlib.sha256(
            json.dumps(messages, ensure_ascii=False).encode()).hexdigest()
        started = time.time()
        outcome = "ok"
        try:
            response = (self._transport or _post)(body)
        except LLMError as exc:
            outcome = f"error: {str(exc)[:200]}"
            self._audit(purpose, prompt_sha, 0, 0, 0.0, outcome, round(time.time() - started, 3))
            raise
        usage = response.get("usage") or {}
        input_tokens = int(usage.get("prompt_tokens") or 0)
        output_tokens = int(usage.get("completion_tokens") or 0)
        priced = cost(self.model, input_tokens, output_tokens)
        try:
            content = _parse_json(response)
        except LLMError:
            outcome = "error: invalid JSON"
            self._record(input_tokens, output_tokens, priced["eur"])
            self._audit(purpose, prompt_sha, input_tokens, output_tokens, priced["eur"],
                        outcome, round(time.time() - started, 3))
            raise
        self._record(input_tokens, output_tokens, priced["eur"])
        self._audit(purpose, prompt_sha, input_tokens, output_tokens, priced["eur"], outcome,
                    round(time.time() - started, 3), response.get("provider"))
        return {"content": content, "usage": {"input_tokens": input_tokens,
                                              "output_tokens": output_tokens,
                                              "eur": priced["eur"]},
                "provider": response.get("provider"), "model": self.model}

    def _record(self, input_tokens: int, output_tokens: int, eur: float) -> None:
        self.usage.calls += 1
        self.usage.input_tokens += input_tokens
        self.usage.output_tokens += output_tokens
        self.usage.eur += eur
        row = self.usage.models.setdefault(self.model, {"calls": 0, "input_tokens": 0,
                                                        "output_tokens": 0, "eur": 0.0})
        row["calls"] += 1
        row["input_tokens"] += input_tokens
        row["output_tokens"] += output_tokens
        row["eur"] = round(row["eur"] + eur, 8)

    def _audit(self, purpose: str, prompt_sha: str, input_tokens: int, output_tokens: int,
               eur: float, outcome: str, seconds: float, provider: str | None = None) -> None:
        row = {
            "ts": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "run_id": self.run_id,
            "provider": PROVIDER,
            "provider_route": provider,
            "model": self.model,
            "endpoint": ENDPOINT,
            "purpose": purpose,
            "data_class": self.data_class,
            "prompt_sha256": prompt_sha,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_eur": eur,
            "outcome": outcome,
            "seconds": seconds,
        }
        self.audit_path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(self.audit_path, os.O_APPEND | os.O_CREAT | os.O_WRONLY, 0o600)
        with os.fdopen(fd, "a") as handle:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


def _parse_json(response: dict) -> dict:
    try:
        choice = response["choices"][0]
        text = choice["message"]["content"] or ""
    except (KeyError, IndexError, TypeError) as exc:
        raise LLMError("response has no assistant message") from exc
    if not text.strip():
        reason = choice.get("finish_reason")
        raise LLMError(f"model returned no content (finish_reason={reason!r})")
    text = text.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
    try:
        parsed = json.loads(text)
    except ValueError as exc:
        raise LLMError(f"model output is not JSON: {text[:120]}") from exc
    if not isinstance(parsed, dict):
        raise LLMError("model output must be a JSON object")
    return parsed
