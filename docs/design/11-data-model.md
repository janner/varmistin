# 11 Käsitemalli, skeemat ja tulostekontrahti

Tavoite: kontrahti, jota CLI, UI, CI, kanban ja katselmoija lukevat. `passed` on todistettava.

## 1. Käsitteet ja elinkaari

| Käsite | Merkitys | Elinkaari |
|---|---|---|
| Repo | git-repositorio + `.varmistin.yaml` + `.varmistin/scenarios/` | pysyvä |
| Environment | reseptistä johdettu ympäristö + fingerprint + tila | `not_built -> building -> ready -> needs_preparation` (fingerprint muuttui) / `failed` |
| Scenario | hyväksytty käyttäjäpolku: steps + expected + driver | proposed -> approved -> version; hash |
| Proposed scenario | generatorin ehdottama skenaario runissa, ei vielä repossa | ehdotettu -> ajettu -> hyväksytty/hylätty |
| Run | yksi ajo tietylle revisiolle ja valitulle skenaariojoukolle | `queued -> inspecting -> preparing -> generating -> testing -> aggregating -> publishing -> done` |
| ScenarioRun | yhden skenaarion ajo runissa | oma outcome, evidence-kansio, flaky-lippu |
| Criterion | yksi expected-kriteeri | oma outcome + evidence-viite |
| Evidence | kuva, video, trace, HTTP-parit, loki, teksti | liitetään manifestiin hashilla |
| Handoff | korjauspaketti kanbanille/PR:ään/tekstinä | luotu -> avoin/suljettu |

## 2. Scenario YAML

```yaml
version: 1
id: checkout-save20
title: Checkout with a coupon
goal: Complete an order with a valid discount and verify the recorded charge.
driver: browser
steps:
  - { action: goto, url: "{{base_url}}/product/canvas-tote" }
  - { action: click, role: button, name: "Add to cart" }
  - { action: goto, url: "{{base_url}}/cart" }
  - { action: fill, label: "Coupon code", value: "SAVE20" }
  - { action: click, role: button, name: "Apply" }
  - { action: click, role: button, name: "Complete checkout" }
expected:
  - id: E1
    ears: "WHEN a valid SAVE20 coupon is applied to a $100 order THEN the order total SHALL be $80.00"
    check: { kind: assertion, role: status, name: "Order total", matcher: have_text, expected: "$80.00" }
  - id: E2
    ears: "WHEN checkout completes with SAVE20 THEN the recorded charge SHALL equal the order total"
    check: { kind: assertion, role: status, name: "Simulated charge", matcher: have_text, expected: "$80.00" }
  - id: E3
    ears: "WHEN the confirmation page reloads THEN the discount SHALL remain visible"
    check: { kind: visual, rubric: "Order total still shows $80.00 and discount -$20.00 after reload", timeout_ms: 5000 }
fixture: seed-canvas-tote
source: { type: pr, revision: "9f2c4a1", files: ["app/checkout/page.tsx", "app/api/orders.ts"] }
timeout_s: 120
data_class: test
```

Esimerkki salaisuuden käytöstä: `fill`-arvo on `{{secret:TEST_LOGIN}}`, ei selväkieli. Skenaariossa ei ole salaisuuksia, ja `mask_selectors` on pakollinen, jos skenaario käyttää salaisuutta tai sisältää kirjautumisnäkymän, jota visio-judge ei saa kuvata (D3 §5).

```yaml
version: 1
id: demo-weekly-export
title: Weekly export writes one CSV per day
goal: Running the export produces the expected CSV rows.
driver: cli
steps:
  - { action: run, argv: ["python", "-m", "demo.export", "--week", "2026-W51"], cwd: "{{repo}}", save_as: export }
expected:
  - { id: E1, ears: "WHEN export runs for a complete week THEN it SHALL exit 0", check: { kind: exit, expected: 0 } }
  - { id: E2, ears: "WHEN export runs THEN it SHALL write exactly 7 rows", check: { kind: file, path: "out/2026-W51.csv", matcher: csv_rows, expected: 7 } }
```

**Skeema** (`scenario.v1.json`, draft 2020-12): pakolliset `version,id,title,goal,driver,steps,expected`; `steps` 1-7 objektia, joissa `action` pakollinen; `expected` 1-20 objektia, joissa `id,ears,check`; `check.kind` ∈ {assertion, http, file, exit, visual}; `source.type` ∈ {pr, local, repo, manual, card}; `data_class` const `test`; `mask_selectors` valinnainen lista. Tuntematon ylätason kenttä hylätään (5). Check-kohtaiset lisäkentät validoidaan ajurikohtaisesti. Täysi JSON Schema on repossa `varmistin/schema/scenario.v1.json` ja testataan `jsonschema`-validointina.

**Lint-säännöt** (generaattorin ja hyväksynnän portti):
L1 jokainen kriteeri on koneellinen check tai visuaalinen rubriikki; L2 ei tautologiaa; L3 3-7 askelta (kova raja 7); L4 vain `{{base_url}}`/`{{repo}}`-paikallisia osoitteita; L5 ei selväkielisiä salaisuuksia, vain `{{secret:NAME}}`; L6 vähintään yksi negatiivinen tai rajaskenaario, jos muutos koskee validointia; L7 skenaario käyttää fixturea eikä tuotantodataa; L8 jos skenaariossa on `{{secret:*}}` tai kirjautuminen, `mask_selectors` on annettu ja `visual`-kriteeri ei kohdistu kirjautumisnäkymään.

## 3. Tulostaksonomia (kanoninen, sama kuin R1)

Käytetään R1:n nimiä kaikkialla (result.json, ledger, UI, PR-kommentti). Skenaario- ja kriteeritasolla käytetään samaa joukkoa; `in_progress` on vain kesken oleva tila, ei lopputulos.

| Outcome | Merkitys | Pass? |
|---|---|---|
| `passed` | jokainen kriteeri todistettu positiivisesti | kyllä |
| `bugs` | vähintään yksi todistein tuettu tuotevirhe | ei |
| `blocked` | suoritus-, setup- tai infrastruktuurivirhe esti testauksen | ei |
| `unsupported` | vaadittu havaintoaika ylittää budjetin eikä tuettua tapaa ole | ei |
| `blockers` | sovelluksen edellytys puuttuu (tunnus, oikeus, integraatio, testidata) | ei |
| `failed` | skenaarioita epäonnistui, luokittelu puuttuu tai on kesken | ei |
| `inconclusive` | havainnot eivät riitä luotettavaan tulokseen | ei |
| `skipped` | skenaarioita ei valittu | ei |
| `superseded` | uusi head tai uusi ajo syrjäytti; pysäytetty ajo | ei |
| `generated_not_run` | skenaariot generoitiin, ei ajettu | ei |
| `in_progress` | kesken (ei lopputulos) | ei |

**Prioriteetti (run ja skenaario):** `bugs` > `blocked` > `unsupported` > `blockers` > test verdict -ryhmä. Test verdict -ryhmässä järjestys: `failed` (yksikin luokittelematon epäonnistuminen) > `inconclusive` (muuten yksikin epävarma) > `passed` (kaikki positiivisesti todistettu). Jos mitään ei valittu: `skipped`; jos vain generoitiin: `generated_not_run`. Kriteerit käyttävät osajoukkoa `{passed, bugs, blocked, blockers, unsupported, inconclusive}`. Property-testi kaikille outcome-pareille.

## 4. Exit-koodit ja JSON-kontrahti

| Koodi | Run-tulos | Huom |
|---|---|---|
| 0 | `passed` | vain tämä on vihreä |
| 2 | `bugs` | |
| 3 | `blocked`, `blockers`, `unsupported` | |
| 4 | `inconclusive`, `failed` | |
| 5 | config/usage-virhe | ei runia |
| 6 | `skipped`, `generated_not_run` | |
| 7 | `superseded` | pysäytetty tai korvattu ajo |

`in_progress` ei ole exit-koodi: CLI odottaa ajon valmistumista (tai palauttaa 5 jos `--no-wait` pyydetään kesken, mitä ei v1:ssä tarvita). `--json` tulostaa `varmistin.result.v1`-objektin stdoutiin:

```json
{
  "schema": "varmistin.result.v1",
  "run_id": "r-20261223-114512-7f3a",
  "repo": "demo-shop",
  "revision": {"head": "9f2c4a1", "dirty": false, "patch_sha256": null, "branch": "pr-482"},
  "environment_fingerprint": "sha256:...",
  "outcome": "bugs",
  "exit_code": 2,
  "started_at": "2026-12-23T09:45:12Z",
  "finished_at": "2026-12-23T09:45:38Z",
  "scenarios": [
    {"id": "checkout-save20", "hash": "sha256:...", "outcome": "bugs", "flaky": false, "criteria": [
      {"id": "E1", "outcome": "passed", "evidence": ["scenarios/checkout-save20/screenshots/e1.png"]},
      {"id": "E2", "outcome": "bugs", "observed": "Simulated charge $100.00", "evidence": ["scenarios/checkout-save20/screenshots/e2.png", "scenarios/checkout-save20/logs/e2.log"]}
    ]}
  ],
  "artifacts": {
    "manifest": "manifest.json", "report": "report.md",
    "fix_prompt": "fix-prompt.md",
    "scenario_dir": "scenarios/checkout-save20/"
  },
  "cost": {"llm_calls": 3, "input_tokens": 8400, "output_tokens": 1200, "eur": 0.0021}
}
```

## 5. Run-manifesti (`manifest.json`)

Pakolliset kentät: `schema: varmistin.manifest.v1`, `run_id`, `repo`, `revision` (head, dirty, patch_sha256, branch/base), `environment_fingerprint`, `environment_state` (`ready` / `needs_preparation`), `env` (config ilman salaisuuksia, image digest, machine), `phases[]` (nimi + started/finished), `scenarios[]` (id, version, hash, source, proposed|saved, flaky), `models[]` (malli, parametrit, käyttö), `usage` (tokenit, kustannus EUR), `started_at`, `finished_at`, `outcome`, `scenario_outcomes[]`, `evidence[]` (path, kind, sha256, bytes, scenario_id, criterion_id), `tool_versions` (python, playwright, chromium, docker, varmistin), `timings` (inspect, prepare, generate, test, aggregate, publish), `platform`. Evidence-hashit lasketaan kirjoitetuista tiedostoista; manifesti nimetään atomisesti.

## 6. Hakemistorakenne

```
~/.varmistin/
  ledger.db                 SQLite (WAL)
  audit.jsonl               LLM-kutsujen audit (ei promptin sisältöä)
  auth.yaml                 API-tokenit, skoopit, repo-ACL:t (0600)
  KILL                      kill switch
  secrets/<repo>.env        testitunnukset (0600)
  runs/<run_id>/
    manifest.json  result.json  report.md  fix-prompt.md  change-map.json
    proposed-scenarios/*.yaml
    scenarios/<scenario_id>/scenario.yaml
    scenarios/<scenario_id>/screenshots/*.png
    scenarios/<scenario_id>/video.webm
    scenarios/<scenario_id>/video-short.webm
    scenarios/<scenario_id>/trace.zip
    scenarios/<scenario_id>/http/*.json
    scenarios/<scenario_id>/logs/*.log
    scenarios/<scenario_id>/events.jsonl
  env/<repo>/<fingerprint>/ meta.json + build-kansio
  work/<run_id>/            checkout + patch, poistetaan ajon jälkeen
```

Evidence-taulukko ajureittain:

| Driver | Todisteet |
|---|---|
| browser | kuvakaappaukset, `video.webm`, `video-short.webm` (idle-leikattu, ffmpeg), `trace.zip` (aikajanat), `http/*.json` (metodi, polku, status, kesto, redaktoidut rungot), lokit |
| http | `http/*.json` pyyntö/vastaus-pareina, lokit; ei videota/tracea |
| cli | exit-koodi, stdout/stderr-katkelmat, tuotostiedostot `logs/`issa; ei videota/tracea |

`video-short.webm` tehdään, jos ffmpeg löytyy (runner-kuvassa on); puuttuva lyhenne ei muuta tuomiota ja kirjautuu manifestiin. `fix-prompt.md` syntyy automaattisesti jokaisesta `bugs`/`failed`-skenaariosta.

## 7. SQLite

```sql
CREATE TABLE environments (
  repo TEXT, fingerprint TEXT, status TEXT, image_digest TEXT,
  built_at INTEGER, last_used_at INTEGER, PRIMARY KEY (repo, fingerprint)
);
CREATE TABLE runs (
  id TEXT PRIMARY KEY, repo TEXT, revision_sha TEXT, dirty_patch_sha TEXT,
  env_fingerprint TEXT, trigger TEXT, phase TEXT, outcome TEXT,
  created_at INTEGER, started_at INTEGER, finished_at INTEGER,
  cost_eur REAL, manifest_path TEXT
);
CREATE TABLE scenarios (
  id TEXT, version INTEGER, repo TEXT, yaml_sha TEXT,
  approved_at INTEGER, retired_at INTEGER, PRIMARY KEY (id, version)
);
CREATE TABLE run_scenarios (
  run_id TEXT, scenario_id TEXT, scenario_hash TEXT, outcome TEXT,
  flaky INTEGER DEFAULT 0, evidence_dir TEXT, PRIMARY KEY (run_id, scenario_id)
);
CREATE TABLE handoffs (
  id TEXT PRIMARY KEY, run_id TEXT, scenario_id TEXT, target TEXT,
  ref TEXT, body_sha TEXT, created_at INTEGER, closed_at INTEGER
);
CREATE TABLE run_events (
  run_id TEXT, kind TEXT, payload TEXT, created_at INTEGER
);
```

`run_events.kind` ∈ {`phase`, `comment`, `outcome`, `handoff`, `error`, `superseded`, `stop`}. `environments.status` ∈ {`not_built`, `building`, `ready`, `needs_preparation`, `failed`}. SQLite on indeksi; `runs/<id>` on totuus.

## 8. Invariantit (testit)

1. `passed` vaatii jokaiselta kriteeriltä positiivisen evidence-viitteen; muuten outcome on `inconclusive` (testi: build result ilman evidenceä).
2. Jokainen `evidence[].path` on suhteellinen, löytyy, ei symlink, sha256 täsmää manifestiin.
3. Skenaarion hash täsmää manifestiin ja `scenarios.yaml_sha`hin; muutos ilman uutta hyväksyntää -> exit 5, ei ajoa.
4. Dirty patchin sha256 ja `revision.dirty` ovat manifestissa local-runissa.
5. Valmis run on muuttumaton; jälkikäteismuutos havaitaan hash-vertailulla.
6. Uusi **head** samalle PR:lle merkitsee vanhan aktiivisen ajon `superseded`; saman headin uusi komento ei luo ajoa (vastaa "already testing"); aktiivisia ajoja per `(repo, head)` ≤ 1.
7. `blocked`, `blockers`, `inconclusive`, `skipped`, `unsupported`, `superseded`, `failed` eivät tuota exit-koodia 0 eivätkä kasvata pass-prosenttia.
8. Prioriteettifunktio on property-testattu kaikilla outcome-pareilla (mukaan lukien test verdict -ryhmän sisäinen järjestys).
9. Setup-ajoja testivaiheessa per run = 0: setup ajetaan vain buildissa, joka on erillinen `env build` tai preparing-vaiheen ali-vaihe (`preparing.build`, ei oma kanoninen vaihe). Lämmin run = 0 setup-ajoa. Laskuritesti kattaa sekä `env test`in että warm-runnin.
10. `flaky: true` ei ole `passed`: se kirjautuu resultiin ja manifestiin eikä kasvata pass-prosenttia.
11. `in_progress` ei ole terminal eikä exit-koodi.
12. `needs_preparation`- tai `failed`-ympäristössä `verify` palauttaa 5 ja kirjaa syyn, ei aja skenaarioita.
13. `gh`-kommentin muokkaus tai poisto ei muuta ajon tilaa; `varmistin stop <run>` asettaa `superseded` ja kirjaa `stop`-eventin.

## 9. Retentio ja migraatio

- Media (kuvat, video, trace, http, lokit) 30 pv; `bugs`-ajon media 90 pv **vain kun sillä on avoin handoff**, muuten 30 pv. Manifesti, result, fix-prompt ja hashit jäävät pysyvästi.
- Globaali mediakiintiö 10 GB `runs/`-kansiossa; ylityksessä `gc` eviktoi vanhimmat mediat (LRU) ja jättää manifestin; ennen ajoa vaaditaan 5 GB vapaata. Eviktointi kirjataan ledgeriin. Testi: kiintiön ylitys poistaa vanhimman median, ei uusinta.
- Skeemaversio `version: 1`; tuntematon versio -> exit 5. Migraatio on yksi funktio, ei frameworkia.

## 10. Esimerkit

**(a) PR-run, kaksi skenaariota, 1 bug:** `outcome: bugs`, exit 2. `checkout-save20` outcome `bugs`, criteria E1 `passed`, E2 `bugs`, E3 `inconclusive`; `signup` `passed`. Run-tulos `bugs` > `passed`. Skenaariokansio `scenarios/checkout-save20/` sisältää kuvan E2:lle, videon ja tracen. `fix-prompt.md` syntyy E2:sta. PR-kommentti "2 scenarios: 1 bug, 1 passed".

**(b) Local-run, preparing-vaiheen automaattinen build kaatuu:** `outcome: blocked`, exit 3; skenaariot `generated_not_run` (ei ajettu); `manifest.phases` näyttää `preparing`-vaiheen keskeneräisenä ja `logs/build.log` syyn. Erillinen `varmistin env build` kaatuu exit 5:llä eikä luo runia; seuraava `verify` palauttaa 5 (ympäristön tila `failed`/`needs_preparation`), kunnes `env build` onnistuu. `blockers` on eri asia: ympäristö on pystyssä, mutta skenaario tarvitsee puuttuvan `TEST_LOGIN`-tunnuksen.
