# 14 Käyttöliittymät, triggerit ja korjauskädenojennus

Tavoite: Varmistin tulee osaksi kaikkea koodityötä käsin, agentilta, PR:stä, cronista ja kanbanilta, ilman että jokainen käyttäjä rakentaa oman integraation.

## 1. CLI

| Komento | Mitä tekee | Tärkeimmät optiot |
|---|---|---|
| `varmistin init` | luo/validoi `.varmistin.yaml`in ja skenaariokansion | `--repo`, `--mode service|command` |
| `varmistin env build` | rakentaa sovelluskuvan + `/deps`-kerroksen (setup vain täällä) | `--force` |
| `varmistin env test` | build/start/ready/fixtures + selftest; tulostaa vaiheajat | `--keep` |
| `varmistin verify` | local-run nykyisestä työpuusta (dirty patch huomioiden); odottaa valmistumista | `--pr <n>`, `--scenario <id>`, `--json`, `--instructions "..."`, `--dev-local` (vain demo, vaihe 0) |
| `varmistin run <id>` | aja yksi tallennettu skenaario | `--repo`, `--json` |
| `varmistin scenarios list|generate|approve|retire` | kirjasto ja ehdotukset | `--run <id>`, `--yes` |
| `varmistin stop <run>` | pysäyttää ajon (vain ajonäkymä/CLI), tila `superseded` | |
| `varmistin report <run>` | md/html/json raportti | `--format`, `--open` |
| `varmistin handoff <run>` | korjauspaketti: kanban, PR-kommentti, markdown | `--kanban`, `--board`, `--assignee`, `--scenario`, `--print` |
| `varmistin evidence verify <run>` | tarkistaa evidence-hashit ja kertoo eviktoidut tiedostot | |
| `varmistin serve` | UI + JSON-API 127.0.0.1:8789 | `--port` |
| `varmistin pr-poll` | kertaluontoinen PR-kierros (cron kutsuu) | `--repo` |
| `varmistin gc` | retentio, mediakiintiö ja siivous | `--run`, `--repo`, `--all-media` |
| `varmistin kill` | globaali kill switch `~/.varmistin/KILL` | `--clear` |

Kaikki ajot noudattavat D2:n exit-koodeja: 0 `passed`, 2 `bugs`, 3 `blocked`/`blockers`/`unsupported`, 4 `inconclusive`/`failed`, 5 config, 6 `skipped`/`generated_not_run`, 7 `superseded`. `--json` on koneellinen kontrahti.

Työnkulut:
1. **Agentti korjasi bugin:** `varmistin verify --json` -> uusi run dirty patchista; valmis vasta kun kriteerit `passed` todisteella; `blocked`/`blockers`/`inconclusive` ei ole valmis.
2. **PR avattiin:** `pr-poll` huomaa PR:n tai kommentin, generoi PR-skenaariot, ajaa, päivittää yhtä kommenttia.

## 2. PR-integraatio: `gh`-poller Hermes-cronista

Vaihtoehdot: (a) GitHub Actions -workflow self-hosted runnerilla, (b) `gh`-poller + cron (valinta), (c) webhook. Valinta (b): ei uutta palvelua, toimii nykyisellä `gh`-authilla (scope `repo`), ei sisäänpääsyä sisäverkkoon. GitHub-tili ja private-repo.

`pr-poll` (Hermes-cron 3 min välein):

- Hakee auki olevat PR:t ja kommentit konfiguroiduista repoista (`~/.varmistin/repos.yaml`).
- Kommenttitriggeri: uusi kommentti, jonka rivi alkaa `@varmistin verify` eikä ole koodiblokissa eikä review-threadin vastaus; yksi kommentti = yksi ajo; muokkaus ei käynnistä uutta; `instructions` välittyy runille.
- **Automaattinen PR-ajo** vain kun `auto_run: true` ja valintasäännöt täyttyvät (UI-, API-, validointi-, oikeus-, data- ja taustatyömuutokset; docs/testi/CI/build/infra/loki-refaktorointi pois; `@varmistin` ohittaa suodatuksen). Ohittaa: draftit, botin avaamat, suljetut/yhdistetyt, **julkiset GitHub-repositiot** ja forkit.
- Yksi aktiivinen ajo per `(repo, head)`: uusi **head** -> vanha `superseded`; saman headin toinen komento vastaa "already testing" eikä luo ajoa. Ajon pysäytys vain `varmistin stop <run>`istä (CLI/UI); kommentin muokkaus tai poisto ei muuta tilaa (testi).
- Yksi kommentti per PR (`<!-- varmistin:run -->`), jota PATCHataan **jokaisessa D2:n vaiheessa** (queued -> inspecting -> preparing -> generating -> testing -> aggregating -> publishing -> outcome), ja lopullinen taulukko + linkki UI:hin (`http://<lxc-tailnet>:8789/runs/<id>`, kirjautuminen vaaditaan).
- Yksityinen valintalogiikka on sama kuin R1:ssä; jos skenaarioita ei valita: kommentti "No Verify tests were run.", syy ja arvioidut commitit.
- Auto-run ei käynnisty uudelleen pushista; uusi ajo vaatii komennon headin vaihduttua (M3).

Esimerkki kommentista:

```
Varmistin — PR #482, tested 9f2c4a1
2 bugs · 1 passed · 0 blocked

| Scenario | Outcome | Evidence |
|---|---|---|
| Checkout with a coupon | bugs | scenarios/checkout-save20 (2 screenshots, video) |
| Create an account | passed | ... |
| Reject an invalid coupon | passed | ... |

Reproduce: apply SAVE20 to a $100 order and complete checkout.
Expected: total $80.00, charge $80.00. Observed: total $80.00, charge $100.00.
```

## 3. MCP-palvelin agenttikäyttöön

`varmistin mcp` (stdio) samalla core-kirjastolla:

| Työkalu | Mitä tekee | Vahvistus |
|---|---|---|
| `varmistin_verify` | local-run nykyisestä työpuusta; palauttaa result JSONin | ei |
| `varmistin_run_get` | yhden ajon tila/tulos | ei |
| `varmistin_scenarios_list` | tallennetut + ehdotetut | ei |
| `varmistin_scenario_approve` | hyväksyy ehdotuksen kirjastoon | `confirm: true` pakollinen |
| `varmistin_handoff` | tekee kanban-kortin / korjauspaketin | `confirm: true` |
| `varmistin_fix_prompt` | palauttaa bugien fix-promptin (syntyy aina) | ei |

Rekisteröinti: `hermes -p <profiili> mcp add varmistin --command ~/.local/bin/varmistin --args mcp` (kuvio `hermes-agent`-skillissä). Claude Code ja Codex saavat saman stdio-palvelimen.

## 4. Kanban-handoff ja fix-prompt

- **Fix-prompt syntyy automaattisesti** jokaisesta `bugs`- tai `failed`-skenaariosta `runs/<id>/fix-prompt.md`-tiedostoon (per skenaario osiot: repro, expected/observed, revision, env, evidence-polut, uudelleenajokomento). Se on PR-kommentin linkki ja MCP:n `varmistin_fix_prompt`. Näin "lähetä löydöt korjattavaksi" toimii ilman erillistä ihmiskomentoa; kanban-kortti on erillinen valinta.
- Kanban-kortti: `varmistin handoff <run> --kanban --scenario <id>` (tai UI-nappi). Config `.varmistin.yaml` `handoff: {kanban_board, assignee, auto_kanban: false}`; `auto_kanban: true` on opt-in parannus, ei oletus eikä automaattinen ticket (M18 säilyy: Varmistin ei luo ticketeitä oletuksena).
- Kortin otsikko `[Varmistin] <skenaario> — bugs`, assignee `coder`, prioriteetti 70, body = fix-prompt + evidence-polut `~/.varmistin/runs/<run_id>/scenarios/<id>/...`; media `kanban attach`illa vain pyydettäessä.

```markdown
## Reproduce
1. ... (skenaarion askeleet)
Expected: E2 recorded charge = total ($80.00)
Observed: simulated charge $100.00 (screenshots/e2.png)

## Context
repo: owner/private-repo · revision: 9f2c4a1 (dirty: no)
environment: docker, fingerprint sha256:...
run: r-20261223-114512-7f3a · scenario: checkout-save20 v3

## Evidence
scenarios/checkout-save20/screenshots/e2.png
scenarios/checkout-save20/video.webm (0:24) · trace.zip · logs/e2.log

## Definition of done
Aja: varmistin verify --scenario checkout-save20 --json
Valmis kun skenaario on `passed` ja jokaisella kriteerillä on todiste.
```

## 5. Hermes-integraatio

- **Skill `varmistin`** (vaihe 3): trigger "kun koodia on muutettu tai agentti sanoo tehtävän olevan valmis"; ohjaa ajamaan `varmistin verify --json` ja liittämään run_id.
- **AGENTS.md-sääntö** (D3 §8) kopioidaan repoihin; se on ainoa "valmis"-määritelmä.
- **Cronit** Hermes-cronista: `pr-poll` 3 min, `gc` päivittäin, yöregressio (saved-skenaariot `main`ille) valinnainen, viikoittainen benchmark valinnainen.
- **Matrix-ilmoitus** vain tilan muutoksesta (uusi `bugs`, uusi `blocked`) `hermes send`illä; ei jokaisesta ajosta, ei salaisuuksia.

## 6. UI, JSON-API ja pääsynhallinta

`varmistin serve` FastAPI + staattinen HTML/CSS/JS, 127.0.0.1:8789, tailnet `tailscale serve`llä. Tailnet rajaa verkon, mutta **pääsy vaatii aina tokenin** (M14/M16):

- `~/.varmistin/auth.yaml` (0600): tokenit, jokaisella `role: reader|writer`, `scope: [run:read, run:write, evidence:read, logs:read]`, `repos: [..]`. `reader` = `run:read`, `evidence:read`, `logs:read`; `writer` = + `run:write`. Oletus yksi paikallinen writer-token; uusi token luodaan `varmistin token add`illa.
- API: `Authorization: Bearer <token>`. Puuttuva/väärä token -> 401; skoopin tai repo-ACL:n puute -> 403. Evidence- ja logi-endpointit tarkistavat `evidence:read`/`logs:read` **ja** että runin repo kuuluu tokenin `repos`-listaan. Testi: reader ilman repoa -> 403; writer + repo -> 200.
- UI: token syötetään kerran selaimen localStorageen; sen jälkeen sivut latautuvat API:n kautta. Ei omaa käyttäjähallintaa, ei salasanoja.
- PR-triggerin oikeus: `gh api` tarkistaa, että kommentoijalla on repo-write ja ettei käyttäjä ole botti/fork; ilman oikeutta vastataan viesti (R1 M1/M16).

| Sivu | Sisältö |
|---|---|
| Runs | lista: aika, repo, revision, outcome, kesto, kustannus; suodatin repo/outcome |
| Run detail | verdict-palkki, per-scenario-taulukko, kriteerit (expected vs observed), kuvakaappaukset, video (myös lyhennetty), trace-linkki, HTTP-loki, "Copy fix-prompt", "Luo kanban-kortti", "Stop run" |
| Scenarios | saved-kirjasto + ehdokasskenaariot (approve/hylkää), YAML-näkymä |
| Handoffs | luodut kortit/promptit tiloittain |

JSON-API (sama data kuin UI): `GET /api/runs`, `GET /api/runs/<id>`, `GET /api/runs/<id>/result`, `GET /api/runs/<id>/evidence/<path>` (polku run-kansion sisällä, ei symlinkkejä), `GET /api/scenarios`, `POST /api/scenarios/<run>/<id>/approve`, `POST /api/runs/<id>/handoff`, `POST /api/runs/<id>/stop`. Kirjoittavat endpointit vaativat `run:write`.

Ulkoasu: kevyt, nopea, selkeä; outcome-värit; `impeccable`-skill. Evidencen katselu on ensisijainen käyttöliittymä.

## 7. Raportit

- **Konsoli:** yksi rivi per skenaario, kesto, run_id, exit-koodi.
- **`report.md`:** verdict, taulukko, per-kriteeri expected/observed, linkit mediaan, "Not checked" -rivi.
- **`result.json`:** D2:n kontrahti.
- **PR-kommentti:** tiivis taulukko + repro + linkki UI:hin. Ei todistetiedostoja julkiseen kommenttiin.

## 8. Käyttöönotto uudessa repossa

1. `.varmistin.yaml` (`varmistin init`) ja `varmistin env test` kunnes ready.
2. `varmistin scenarios generate` (repo scan) -> hyväksy 3-5 ensimmäistä -> `varmistin verify`.
3. Toista muutokselle (`varmistin verify` diffistä).
4. Valinnaiset: `repos.yaml`, cron, MCP-rekisteröinti, AGENTS.md-sääntö, token.

Aika: ensimmäinen repo 30-60 min, uusi repo 10-20 min. Ilman ihmistä: generointi, ajo, tuomio, raportti, fix-prompt. Ihminen hyväksyy uudet skenaariot kirjastoon ja uuden repon ympäristön.

## 9. Avoimet päätökset Jannelle

1. **Auto-run PR:n avautuessa:** suositus päälle private-repoille; pois = jokainen ajo vaatii `@varmistin verify` -kommentin.
2. **Auto-handoff kanbanille:** suositus pois oletuksena (fix-prompt syntyy aina); päälle myöhemmin kun ensimmäiset 20 bugia on käyty läpi.
3. **MCP ja UI v1:een:** suositus kyllä; ilman niitä CLI ja fix-prompt toimivat mutta "kaikessa koodityössä" -tavoite jää vajaaksi.
