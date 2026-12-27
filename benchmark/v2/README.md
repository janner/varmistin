# Benchmark v2: the same 12 seeded bugs, the generator quality round

v1 (`benchmark/`, `docs/measurement-report.md`) is frozen: its numbers never change. This
directory repeats the same protocol with the generator that answers v1's root causes, and it
carries its own freeze, runs and results.

Same rules as v1 (design 15 §1-3): one synthetic app (`demo/shop`), 12 patches one bug each,
the clean tree as the baseline, the production generation path
(`repo_analysis.analyze` -> `generator.generate`) per patch with the patch applied, scenarios
and their sha256 frozen in a commit before the first run, 2 rounds x 13 runs through
`varmistin verify` in the Docker sandbox, outcomes as they fall.

What changed is only the generator: the quality round ran prompt versions 2-5, and the measurement
used version 5 with six gates (`docs/measurement-report-v2.md` has the full protocol and results):

| Gate | Rule | v1 failure it targets |
|---|---|---|
| facts | app README (whole), the changed file as of HEAD, the modules it imports | prices, SAVE20 -$20.00, express $5.00 never reached the model |
| E-value | money = a repo number, 2x it, or a ± of two; text word for word (case); discount negative | $20.00 vs -$20.00, "Canvas Tote" vs "Canvas tote", invented $15.00 shipping |
| route | a browser scenario must open the page that renders the changed module | b09 asserted the cart total and never opened `/order` |
| page | a criterion's `aria-label` must be on the page opened last | `[aria-label=Cart]` was on the product page, not `/cart` |
| case | a diff that removes `toUpperCase`/`toLowerCase` accepts the case variant instead of rejecting it | b03's "save20 is rejected" would have broken the clean run |
| check | one extra LLM call re-derives every value and must quote the repo line it used | values the model recomputed wrong |

Two LLM calls per generation (draft + check). The check round's corrections and their quotes are
frozen in `frozen/index.json` (`variants.<id>.corrections`), so the derivation is auditable
without rerunning the model.

```bash
~/.varmistin/venv/bin/python benchmark/v2/run.py generate   # freeze into v2/frozen
git add benchmark/v2 && git commit -m "benchmark v2: freeze scenarios"
~/.varmistin/venv/bin/python benchmark/v2/run.py run        # 2 rounds, 26 runs
~/.varmistin/venv/bin/python benchmark/v2/run.py report     # result.json + CSV + metrics
```

`variants.toml` copies v1's 12 variants unchanged (same patches, same declared `route` per
patch), so coverage is marked by the same rule under the same conditions. Do not edit
`frozen/` after its commit: `run` refuses a scenario whose hash changed.
