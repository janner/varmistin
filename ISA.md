---
project: varmistin
phase: climbing
updated: 2027-01-01
---
# ISA — Varmistin

## Ideal State

### L3 — one sentence
Kun kuka tahansa (ihminen tai agentti) avaa muutoksen, varmistin kertoo evidensillä, rikkoiko se käyttäjän polun — eikä koskaan väitä enempää kuin pystyy näyttämään.

### L2 — summary
Varmistin on itsestään selvä portti: jokainen verdict on jäljitettävissä evidenssiin ja epäselvä tapaus on inconclusive, ei passed.

- Jokainen `passed` nojaa levylle tallennettuun evidenssitiedostoon.
- Epäselvä tapaus on `inconclusive`, ei `passed`; flaky paljastuu uusintayrityksestä.
- Ajo tapahtuu eristetyssä Docker-sandboxissa ilman egressiä ja ilman docker.sockia.
- Benchmark v3 mittaa samaa putkea: 12/12 havaittu, 0/12 false pass, puhdas baseline `passed`.

### L1 — full articulation
Varmistin on itse hostattu QA- ja verifiointityökalu itsenäiselle verkostolle: se muuttaa koodimuutoksen käyttäjäpoluiksi ja ajaa ne eristetyssä Docker-sandboxissa (selain, HTTP, CLI), ja jokainen verdict nojaa levylle tallennettuun evidenssiin — kuva, video, trace, loki, pyyntö/vastaus-pari. Se ei ole CodeRabbit Verify -SaaS, ei lintteri, ei pelkkä näköön nojaava tuomari eikä fuzzeri; se ei tue firmwarea, sarjaporttia, mobiiliajuria, SaaS-kohteita, laskutusta eikä automergea (v1:n rajat). Kriittinen kriteeri ei ole koskaan `passed` ilman tiedostoa, joka sen näyttää.

## Criteria

| id | criterion | falsifier | check | evidence |
|---|---|---|---|---|
| C1 | Yksikkötestit ja lint menevät läpi | `make check` palauttaa ei-nollan | `make -C ~/varmistin check` | 2027-01-01: ruff ok, 220 passed, 6 skipped |
| C2 | Benchmark v3: kattavuus 12/12, havainto 12/12 molemmilla kierroksilla, 0/12 false pass, puhdas baseline `passed` | jokin benchmark/v3/result.json metreistä ei täytä arvoa | `python3 -c "import json; m=json.load(open('benchmark/v3/result.json'))['metrics']; assert m['coverage']['covered']==12; assert all(d['detected']==12 for d in m['detection'].values()); assert all(f['passed']==0 for f in m['false_pass'].values()); assert m['outcomes']['clean:passed']==2; print('benchmark v3 metrics OK')"` | 2027-01-01: probe OK |
| C3 | `passed` vaatii evidenssitiedoston ja epäselvä tapaus on `inconclusive` | testi tai koodi sallii `passed` ilman evidenssiä | `~/.varmistin/venv/bin/python -m pytest -q tests/test_evidence.py tests/test_outcome.py` | 2027-01-01: 15 passed |
| C4 | Testivaiheen verkko on `--internal`: ei egressiä, ei julkaistuja portteja, ei docker.sockia | selftest päästää vuodon läpi tai testi puuttuu | `~/.varmistin/venv/bin/python -m pytest -q tests/test_docker_sandbox.py -k egress` |  |

## Anti-criteria

- WHEN verdict annetaan, THE SYSTEM SHALL NOT sanoa `passed` ilman evidenssitiedostoa.
- WHEN tapaus on epäselvä tai toinen yritys antaa eri tuloksen, THE SYSTEM SHALL NOT sanoa `passed` (sen on oltava `inconclusive`).
- WHEN repo on julkinen, THE SYSTEM SHALL NOT ajaa PR-triggeriä automaattisesti (vain private + `auto_run: true`).
- WHEN ISA on olemassa, THE SYSTEM SHALL NOT pitää rinnalla toista spesifikaatiota: PREMISE.md on oletuksia ja kortti yhden muutoksen EARS.

## Decisions

| date | decision | because |
|---|---|---|
| 2027-01-01 | L3 ja L1 vahvistettu omistajan suunnaksi | ISA luotiin luonnoksena README:stä ja design 10–15:stä; omistaja kuittasi suunnan ("oikean suuntaisia") |
