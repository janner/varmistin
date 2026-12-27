"""The declared coverage rule and the freeze guard."""

import importlib.util
import json
import shutil
import types
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


def _benchmark(script="benchmark/run.py"):
    spec = importlib.util.spec_from_file_location("benchmark_run", ROOT / script)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_scenario_hits_reads_step_urls_and_check_paths():
    bench = _benchmark()
    doc = {
        "steps": [{"action": "goto", "url": "{{base_url}}/cart?coupon=SAVE20"}],
        "expected": [{"id": "E1", "check": {"kind": "http", "path": "/order"}}],
    }
    assert bench.scenario_hits("/cart", doc) is True
    assert bench.scenario_hits("/order", doc) is True
    assert bench.scenario_hits("/orders", doc) is False


@pytest.mark.parametrize("script",
                         ["benchmark/run.py", "benchmark/v2/run.py", "benchmark/v3/run.py"])
def test_run_refuses_changed_or_missing_frozen_scenario(tmp_path, monkeypatch, script):
    """The freeze guard: a tampered or deleted scenario stops `run` before any Docker work."""
    bench = _benchmark(script)
    frozen = tmp_path / ((ROOT / script).parent / "frozen").relative_to(ROOT)
    shutil.copytree((ROOT / script).parent / "frozen", frozen)
    monkeypatch.setattr(bench, "ROOT", tmp_path)
    monkeypatch.setattr(bench, "FROZEN", frozen)
    index = json.loads((frozen / "index.json").read_text())
    doc = next(d for variant in index["variants"].values() for d in variant["accepted"])
    target = tmp_path / doc["path"]
    original = target.read_bytes()

    target.write_bytes(original + b"\n")
    with pytest.raises(SystemExit, match="frozen scenario changed"):
        bench.cmd_run(types.SimpleNamespace(rounds=1))

    target.unlink()
    with pytest.raises(SystemExit, match="frozen scenario changed"):
        bench.cmd_run(types.SimpleNamespace(rounds=1))
