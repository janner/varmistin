# Varmistin

Agentic QA and verification harness for a self-hosted network. It turns a code change into
user journeys, runs them in an isolated Docker sandbox (browser, HTTP, CLI), and backs every
verdict with evidence on disk: screenshots, video, trace, logs, request/response pairs.

The reference point was CodeRabbit Verify; Varmistin is self-hosted, multi-driver and
evidence-first. A criterion is never `passed` without a file that shows it, and an unclear
case is `inconclusive`, never `passed`.

![Architecture](docs/architecture.svg)

**Status 27.12.2026:** phases 0-7 complete. MIT licence. Public repository:
https://github.com/janner/varmistin

## Quick start

```bash
uv venv ~/.varmistin/venv --python 3.13
uv pip install --python ~/.varmistin/venv/bin/python -e '.[dev]'

make check          # ruff + unit tests, no Docker
make env-build      # app image + /deps layer, also builds varmistin-runner:1
make env-test       # build/start/ready/fixtures/selftest + timings + READY
make converge       # clean + two bug patches in Docker, CONVERGED
make generate       # diff -> LLM generation -> run -> approve (needs an OpenRouter key)
```

`env build` needs Docker and public network for dependencies (npm/pip). The test phase runs in
an `--internal` network: no egress, no published ports, no docker.sock.

## One run

```bash
PY=~/.varmistin/venv/bin/python
$PY -m varmistin env build --repo .                      # once / when the lockfile changes
$PY -m varmistin verify --json --repo .                  # approved scenarios only
$PY -m varmistin verify --generate --json --repo .       # + proposed scenarios from the diff
$PY -m varmistin scenarios approve <run_id> <id> --repo .
```

- The recipe lives in the repo: `.varmistin.yaml` (design 13 §1): `setup`, `mode`
  `service|command`, `machine S|M|L`, `secrets` as names only, `start`/`ready` in service mode,
  `fixtures`, `services`, `tmpfs`.
- `verify` never builds: a changed recipe, lockfile or base image gives exit 5
  (`environment needs preparation`). Run `env build`.
- `--generate` is opt-in: ChangeMap from the diff, one LLM call (plus at most one repair
  call and one retry on an unusable answer), lint gate L1-L8. Proposals run in the same run as
  `proposed`; only `scenarios approve` copies them into the library at their current hash.
- Verdict: mechanical checks first (`assertion`, `http`, `file`, `exit`), vision only for
  `visual` criteria. `passed` needs an evidence file. A failed scenario is retried once, and a
  different second result is `inconclusive` + `flaky`.
- Exit codes: 0 `passed`, 2 `bugs`, 3 `blocked`/`blockers`/`unsupported`, 4
  `inconclusive`/`failed`, 5 config/environment, 6 `skipped`/`generated_not_run`, 7 `superseded`.
- Output: `~/.varmistin/runs/<run_id>/result.json`, `manifest.json`, `change-map.json`,
  `proposed-scenarios/`, evidence under `scenarios/<id>/{screenshots,video.webm,trace.zip,http,logs}`
  and `fix-prompt.md` for every `bugs`/`failed` scenario.
- LLM calls are audited in `~/.varmistin/audit.jsonl` (tokens, cost, provider route, no prompt
  content). Budgets: 40 calls / 200k input / 30k output / 1.50 EUR per run, 20 EUR per month;
  `~/.varmistin/KILL` stops the calls.
- `mode: command` has no start/ready; CLI steps run with `docker exec` in the app container.

## Service, MCP, PR triggers and handoff

```bash
PY=~/.varmistin/venv/bin/python
$PY -m varmistin token add --name local --role writer   # auth.yaml (0600), token shown once
$PY -m varmistin serve                                  # JSON API on 127.0.0.1:8789
curl -H "Authorization: Bearer <token>" http://127.0.0.1:8789/api/runs
$PY -m varmistin mcp                                    # MCP stdio server for coding agents
$PY -m varmistin pr-poll --dry-run                      # one PR round, no mutations
$PY -m varmistin handoff <run> --print                  # repair package, no card
$PY -m varmistin handoff <run> --kanban --board <board> # opt-in kanban card
$PY -m varmistin stop <run>                             # -> superseded
$PY -m varmistin gc [--all-media] [--run <id>]          # retention + 10 GB media quota
$PY -m varmistin evidence verify <run>                  # re-hash a run's evidence
```

- **Auth** (`~/.varmistin/auth.yaml`, 0600): every token has `role: reader|writer`, `scope` and
  `repos` (repo ACL; empty = all). Missing/wrong token -> 401; missing scope or repo -> 403.
- **JSON API:** `GET /api/runs`, `/api/runs/<id>`, `/api/runs/<id>/result`,
  `/api/runs/<id>/evidence/<path>`, `/api/runs/<id>/logs/<path>`, `GET /api/scenarios?repo=`,
  `POST /api/scenarios/<run>/<id>/approve`, `POST /api/runs/<id>/handoff`,
  `POST /api/runs/<id>/stop`. Paths stay inside the run directory; symlinks and `..` are
  rejected.
- **UI:** a single-page view over the API (runs, run detail with images/video/trace/http log,
  fix-prompt, scenarios, handoffs), token in the top bar. Served by `varmistin serve`; exposed
  on the tailnet only.
- **MCP:** six tools (`varmistin_verify`, `varmistin_run_get`, `varmistin_scenarios_list`,
  `varmistin_scenario_approve`, `varmistin_handoff`, `varmistin_fix_prompt`); writes require
  `confirm: true`.
- **PR trigger** (`~/.varmistin/repos.yaml`): auto-run only for private repos with
  `auto_run: true`; drafts, bot PRs, closed/merged PRs, forks and public repos are skipped. One
  comment per PR is PATCHed at every phase. A new head supersedes the old run; `@varmistin
  verify` starts a run for the current head.
- **Handoff:** the fix-prompt is always written; the kanban card only with `--kanban` or
  `.varmistin.yaml handoff.auto_kanban: true`. The card carries repro steps, expected/observed,
  revision, run id and evidence paths.
- **Retention:** media 30 days, `bugs` and open handoffs 90 days; manifests, results,
  fix-prompts and hashes stay. A 10 GB media quota evicts the oldest media with `varmistin gc`.

## Benchmark

`benchmark/` (v1), `benchmark/v2/` and `benchmark/v3/` hold the same twelve seeded bugs and the
clean baseline on the synthetic storefront in `demo/shop/` (design 15 §1). Every patch is one bug
in one file; the public demo is synthetic, with no backend, no real payment and no customer data.

Protocol: the generator runs on the same production pipeline for every patch, the generated
scenarios and the coverage marking are frozen in a commit before any run, and every version
(baseline plus twelve bugs) is run twice in a fresh scenario library. Failed runs stay in the
report. Each version is a separate directory with its own freeze, so a published number never
changes.

```bash
~/.varmistin/venv/bin/python benchmark/v3/run.py generate   # needs OPENROUTER_API_KEY
git add benchmark/v3 && git commit -m "benchmark v3: freeze scenarios"
~/.varmistin/venv/bin/python benchmark/v3/run.py run
~/.varmistin/venv/bin/python benchmark/v3/run.py report
```

| Version | Change | Coverage | Detection | False pass | Clean baseline |
|---|---|---|---|---|---|
| v1 | first measurement | 11/12 | 10/12 | 2/12 | `bugs`, 18/52 criteria |
| v2 | generator quality round, prompt v2-5 | 12/12 | 12/12 | 0/12 | `bugs`, 6/100 criteria |
| v3 | clean-base gate, prompt v6 | 12/12 | 12/12 | 0/12 | `passed`, 0/84 criteria |

v3, measured on 24.12.2026 (26 runs, two rounds, one model): coverage 12/12, detection 12/12 in
both rounds, 0/12 false passes, the clean baseline `passed` with no criterion failing on the
unmodified app, median 41,8 s per run, 0,000147 EUR per run, 0 flaky. The gate that made the
baseline clean is the same for every patch: before the freeze, the criteria are run on the
unmodified tree in the same Docker sandbox, and a criterion that already fails there is dropped
instead of frozen. `docs/measurement-report-v3.md` has the protocol and every table;
`benchmark/v3/frozen/index.json` records every criterion the gate checked and dropped.

## Safety

- The app container runs with `--user 10001:10001 --read-only --cap-drop ALL`, memory/cpu/pids
  limits, no published ports and no docker.sock; the repo is mounted read-only.
- The test phase has no egress; a selftest probes documentation ranges, link-local
  metadata and CGNAT by default. Deployments can set `VARMISTIN_EGRESS_TARGETS` to
  their own internal probes; one leak blocks the run.
- Secrets are passed as names in the recipe and only on the runner's stdin; `{{secret:NAME}}`
  placeholders require `mask_selectors`, and vision never sees login views.
- Demo and benchmark data is synthetic. Production repositories are used only with explicit
  permission; the pilot recipes for them are not part of the public subset.

## Limits (v1)

- Web apps, HTTP APIs and CLI/script jobs that can run in Docker. No firmware flashing, serial
  port, mobile driver, SaaS targets, billing or automerge.
- One concurrent run per repo; one reader/writer token model, no multi-user roles.
- Vision needs OpenRouter: without it visual criteria are `inconclusive`, never `passed`.
- The HTTP driver does not support secrets in headers. The CLI driver runs commands in the app
  container and copies checked files into `logs/`.

## Repository layout

```
src/varmistin/        config, envconfig, provisioner, runner, selftest, driver, evidence,
                      ledger, outcome, scenario, revision, repo_analysis, generator,
                      judge, llm_client, clidrv, httpdrv, reporter, cli,
                      auth, serve, triggers, handoff, mcp, gc, notify
src/varmistin/schema/   env and scenario schemas (packaged)
demo/shop/            Astro storefront + twelve bug patches
benchmark/            variants, frozen scenarios, results, runner script
tests/                gate, ChangeMap, generator, judge, auth, PR, MCP, handoff, gc, CLI,
                      Docker integration tests
docs/                 design 10-15, implementation plan, measurement reports, blog, demo
```

## Documentation

English README; the design and phase documents are in Finnish.

- `docs/20-implementation-plan.md` — phases, risks, definition of done
- `docs/design/10-15` — architecture, data model, generation and judging, environment,
  interfaces, evaluation and CV material
- `docs/measurement-report.md` — benchmark method and measured numbers
- `docs/architecture.svg` — the diagram above, full size
- `docs/demo.md` — the 2 min demo shot list and narration
- `docs/blog-draft.md` — blog/LinkedIn draft (FI and EN), numbers to be filled after measurement
- `docs/release-checklist.md` — what is published, secret scan, licence draft
- `docs/verification-doctrine.md` — the nine verification rules and how varmistin enforces them (Finnish)
- `docs/30-…`, `docs/31-…`, `docs/32-…`, `docs/33-…` — phase results and deviations
- `PREMISE.md` — assumptions and open decisions
