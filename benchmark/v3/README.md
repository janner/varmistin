# Benchmark v3: the same 12 seeded bugs, the clean-base gate

v1 (`benchmark/`, `docs/measurement-report.md`) and v2 (`benchmark/v2/`,
`docs/measurement-report-v2.md`) are frozen: their numbers never change. This directory repeats
the same protocol with one addition to the generator, and it carries its own freeze, runs and
results.

Same rules as v1 and v2 (design 15 §1-3): one synthetic app (`demo/shop`), 12 patches one bug
each, the clean tree as the baseline, the production generation path
(`repo_analysis.analyze` -> `generator.generate`) per patch with the patch applied, scenarios and
their sha256 frozen in a commit before the first run, 2 rounds x 13 runs through
`varmistin verify` in the Docker sandbox, outcomes as they fall.

What changed is the last gate: before a scenario may be frozen, its criteria are run against the
**unmodified tree** in the same sandbox (prompt version 6). A criterion that already fails
without the patch is a false bug, not a test of the diff, so it is dropped; the scenario is frozen
with the criteria that did pass. The gate is deterministic and identical for every patch: it
never looks at the patch when it decides, and it never re-values a criterion to make it pass —
an early draft of this gate fed the failures back to the check round, and the model moved b01's
`$85.00` charge expectation to `$80.00`, which the bug also produces, so the drop is the whole
rule. Every base run, every checked criterion and every drop is recorded in
`frozen/index.json` (`variants.<id>.base_gate`).

The gate exists because v2's clean baseline was not `passed`: 6 of 100 criteria failed on the
unpatched app in four scenarios, because a correct number was read from the wrong element (b01:
the cart's "Order total" instead of the invoice total) or named a row no locator could find
(b06: `role: listitem` plus the row text is not an accessible name).

```bash
~/.varmistin/venv/bin/python -m varmistin env build --repo .   # the base gate runs verify
~/.varmistin/venv/bin/python benchmark/v3/run.py generate      # + base gate, freeze into v3/frozen
git add benchmark/v3 && git commit -m "benchmark v3: freeze scenarios"
~/.varmistin/venv/bin/python benchmark/v3/run.py run           # 2 rounds, 26 runs
~/.varmistin/venv/bin/python benchmark/v3/run.py report        # result.json + CSV + metrics
```

`variants.toml` copies v1's 12 variants unchanged (same patches, same declared `route` per
patch), so coverage is marked by the same rule under the same conditions. Do not edit `frozen/`
after its commit: `run` refuses a scenario whose hash changed.

Two LLM calls per generation (draft + check), plus one verify run of 1-3 scenarios on the clean
tree per patch. The base runs are real runs: their evidence lands in the home's `runs/`
directory like any other run, and they cost no LLM tokens.
