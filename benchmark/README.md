# Benchmark: 12 seeded bugs and a clean baseline

Design 15 §1-3. The target is the synthetic storefront in `demo/shop/`. Each variant is one
patch against the clean tree, one seeded bug, one file. The generator is the production path
(`varmistin verify --generate` uses the same ChangeMap, model, prompt, lint gate and drivers);
only the orchestration below is benchmark-specific.

## Run it again

```bash
# 1. generate scenarios per patch (needs OPENROUTER_API_KEY, design 12 §6)
~/.varmistin/venv/bin/python benchmark/run.py generate

# 2. freeze: the scenarios and the coverage marking are a commit, nobody edits them after
git add benchmark && git commit -m "benchmark: freeze scenarios"

# 3. two rounds: every bug patch and the clean baseline in a fresh scenario library
~/.varmistin/venv/bin/python benchmark/run.py run

# 4. metrics -> benchmark/result.json, result.csv, scenarios.csv
~/.varmistin/venv/bin/python benchmark/run.py report
```

`run` refuses to start if a frozen scenario's hash differs from the freeze index, so a result
can always be traced back to the exact scenario text that produced it. Both rounds use a fresh
`VARMISTIN_HOME` (new ledger, new audit log) and a fresh copy of the scenario library; the
clean run executes the union of all generated scenarios and is the false-bug control.

## Files

| Path | Content |
|---|---|
| `variants.toml` | the 12 patches, the route each bug shows on, the model and temperature |
| `generate.json` | generation provenance: model, prompt hash, per-variant accepted/rejected, tokens, cost |
| `frozen/<variant>/*.yaml` | generated scenarios, id-prefixed per variant, frozen before runs |
| `frozen/index.json` | sha256 per scenario, coverage marking, changed files, driver per patch |
| `runs.json` | raw per-run data behind `result.json` and the CSVs |
| `result.json` | every run: outcome, per-scenario outcomes, timings, tokens, cost, blocked reason, metrics |
| `result.csv` | one row per run (round, variant, outcome, seconds, cost, coverage, ...) |
| `scenarios.csv` | one row per scenario run (criteria passed/bugs/other, flaky) |

## What the numbers mean

- **Coverage**: variants with at least one frozen scenario addressing the declared route. The
  rule is declared in `variants.toml` before generation and applied by `run.py` (`scenario_hits`)
  to the frozen scenarios before any run. An independent review confirms the marking afterwards
  (design 15 §3).
- **Detection**: patch runs whose outcome is `bugs` / 12. Secondary: `bugs` / covered.
- **False pass**: patch runs whose outcome is `passed` / 12.
- **False bug**: clean runs whose outcome is `bugs` / clean runs.
- **Flaky**: scenario runs flagged `flaky` / all scenario runs.
- **Median time**: wall clock of one `varmistin verify` invocation in Docker (start, ready,
  selftest, scenarios, aggregation).
- **Cost / run**: generation cost from `generate.json` plus the run's own LLM calls (vision
  judging), divided by the number of runs. Prices come from `src/varmistin/llm-prices.yaml`.

Failed and interrupted runs stay in the result; they are never dropped.
