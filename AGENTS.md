# AGENTS.md

Varmistin on agenttinen QA- ja verifiointialusta. Lue ennen muutoksia `README.md`, `docs/20-implementation-plan.md` ja `docs/design/11-data-model.md`.

## Ennen handoffia

- `make check` (ruff + pytest)
- `make claims`
- `make converge` (selainajot + evidence-tarkistus)

## Varmistin-sääntö

Kun olet muuttanut koodia tai väität tehtävän valmiiksi, aja `varmistin verify --json`.
Valmis = muutokseen liittyvät skenaariot `passed` ja jokaisella kriteerillä on todiste.
`blocked`, `blockers`, `inconclusive`, `skipped` eivät ole valmis. Liitä raporttiin run_id.
Korjatessasi bugia aja sama skenaario uudelleen.

## Säännöt

- Ei pushia ilman erillistä lupaa. Ei salaisuuksia koodiin, lokiin eikä evidenceen.
- Ei oikeita repoja, tuotantotunnuksia eikä -dataa ilman erillistä lupaa; pilotit käyttävät synteettistä tai testidataa.
- `schema/scenario.v1.json` ja result-kontrahti ovat jäädytettyjä; muutos vaatii migraation ja katselmuksen.
- `~/.varmistin/runs/` evidence on muuttumatonta; älä muokkaa äläkä poista sitä käsin.
- Skenaarion muutos vaatii `varmistin scenarios approve` -hyväksynnän.
- Ajo tapahtuu Docker-sandboxissa (`varmistin env build`, `varmistin verify`); ei host-ajoa eikä `--dev-local`-lippua.
- Salaisuudet vain `TEST_*`-nimin ja synteettinen data; ei tuotantotunnuksia.
- PR-kommentointi ja kanban-handoff vain opt-in; auto-run vain private-repoille.
- Yksi tekijä per tiedosto. Kirjaa kosketukset ja aja testit.
