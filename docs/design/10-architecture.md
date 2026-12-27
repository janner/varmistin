# 10 Arkkitehtuuri ja komponenttirajat

Lähtö: `01-coderabbit-verify.md` (M/I/S-vaatimukset), `02-open-source-landscape.md`, `03-infra-feasibility.md`, `04-security-and-model-policy.md`; yksityiskohdat `11`-`15`. Päätökset ovat ADR-muodossa: päätös, vaihtoehdot, miksi, seuraus.

## 1. Muoto

Yksi pieni paikallinen järjestelmä, ei SaaS-QA-alustaa:

```
varmistin CLI ------+
varmistin serve ----+
cron / PR-poller ---+--> core-kirjasto --> SQLite-ledger + runs/<id>/ -tiedostot
MCP-palvelin -------+          |
                               +--> environment provisioner (docker service|command)
                               +--> drivers (browser | http | cli)
                               +--> generator + judge (llm_client)
                               +--> reporter / handoff (PR, fix-prompt, kanban)
```

Asennus: Python-paketti `varmistin` (venv, Python 3.13.5) ja kerran rakennettu `varmistin-runner:1`-konttikuva (Python + Playwright 1.66.1 + Chromium 1248 + ffmpeg). Ei tietokanta- tai jonopalvelinta, ei frontend-buildia, ei ORM:ää. Sandbox, data ja ledger ovat LXC:ssä; LLM-kutsut (generointi, visio-judge) menevät oletuksena OpenRouteriin data `deny` + ZDR -asetuksin. Ilman cloud-yhteyttä generointi ei toimi ja visiokriteerit jäävät `inconclusive`iksi; Strata on vain tekstivarapolku. Tämä on tietoinen LLM-riippuvuus, ei SaaS-QA-alustan riippuvuus.

Mitattu tällä LXC:llä (R3): Playwright Python tuotti kuvan, videon ja tracen 2,74 s:ssa; yksi web-skenaario vie ~1 Gt RSS ja vapaana on 13,9 Gt. Yksi kone riittää; rinnakkaisuus on säädetty.

## 2. ADR:t

**ADR-1: Python 3.13 -paketti, ei Node/TS.**
Vaihtoehdot: Node 22 + TypeScript (Playwright natiivi, web-pilotin stack) vs Python 3.13.5 (valinta). Perustelu: Playwright Python 1.66.1 on mitattu (2,74 s), ja Hermes, cronit, kanban-CLI sekä useimmat testattavat skriptit ovat Pythonia; yksi kieli kattaa coren, integraatiot ja testit. Seuraus: Playwright- ja Chromium-versiot kiinnitetään runner-kuvaan; web-pilotin Node pysyy omassa Docker-kuvassaan, ei Varmistimen riippuvuutena.

**ADR-2: yksi paikallinen palvelu + CLI saman coren päällä; jono on ledger.**
`varmistin serve` (FastAPI + uvicorn, 127.0.0.1:8789) ja `varmistin` CLI. Jokainen triggeri kirjoittaa `runs`-rivin, joka on jono. Yksi ajaja per kone: ajajaloopin omistaa `serve`; jos `serve` ei ole käynnissä, CLI ottaa ajajan roolin omalle runilleen. Molemmat ottavat `~/.varmistin/executor.lock`in (flock). **Rinnakkaisuus = 1** (asetus; 2 on myöhempi optio, kun muisti/levy on mitattu). Skenaariot ajetaan peräkkäin determinismin vuoksi. SQLite WAL; tilasiirtymät kirjoittaa vain ajaja; osittainen uniikki-indeksi estää kaksi aktiivista ajoa samalle `(repo, head)`ille.
Ei valittu: Redis/Celery tai oma worker-daemon (uusi käyttäjä, salaisuus ja vikapiste ilman mitattua tarvetta). Seuraus: jono ja tila näkyvät SQLitessä ja API:ssa.

**ADR-3: sandbox = Docker + `--internal`-verkko + erillinen runner-kontti.**
Vaihtoehdot: (a) browser isännällä kontin IP:hen, (b) browser samassa kontissa sovelluksen kanssa, (c) runner-kontti samassa `--internal`-verkossa (valinta). (a) rikkoo egress-eston ja vaatii portin; (b) lihottaa sovelluskuvaa ja vaikeuttaa multi-service-ympäristöjä; (c) pitää sovelluskuvan kevyenä, sallii servicet samassa verkossa, ei julkaise portteja, ei ulkoreittiä. Yhden kontin tapaus: `--network none` + runner `--network container:<app>`.

**ADR-4: generointi ja tuomio ovat LLM-avusteisia, mutta tuomio on todiste sidottu.**
Generaattori kirjoittaa skenaariot; koneelliset assertiot ratkaisevat aina ensin; visio-judge vain kriteereille joita ei voi koneellisesti tarkistaa. `passed` vaatii positiivisen todisteen per kriteeri. LLM ei voi muuttaa `passed`-tilaa ilman evidence-riviä. Ei askelkohtaista vapaata agenttia v1:ssä: se maksaisi mallikutsun joka askeleella, rikkoisi sandboxin verkko- ja avainrajan ja tekisi tuomiosta epädeterministisen. Agenttisuus on generaattorissa, rajatussa locator-fallbackissa ja tuomiossa; toteutus on deterministinen ja uusittava.

**ADR-5: ajurit ovat ohut protokolla, ei plugin-framework.**
`Driver`: `prepare(run, scenario)`, `run(run, scenario) -> CriterionResult[]`, `collect(run) -> Evidence[]`. Toteutukset v1: `browser` (Playwright), `http` (httpx/stdlib), `cli` (docker exec app-kontissa). Uusi ajuri = moduuli + rekisteririvi. Ei dynaamista latausta, ei ajurin omaa tuomioloogikkaa.

**ADR-6: ympäristöadapteri on Docker (service ja command); ei host-ajoa; Proxmox vasta tarpeesta.**
Docker hoitaa web/API-sovellukset (`mode: service`) ja CLI/skriptirepot (`mode: command`). Kaikki repo-koodi ajetaan sandboxissa. Host-ajosta on vain vaiheen 0 demo-dev-poikkeus ilman salaisuuksia ja ulkoverkkoa; se poistuu vaiheessa 1. Proxmox on suunniteltu (D4 §4), koodataan vain jos jokin oikea repo sitä vaatii.

**ADR-7: totuuden lähteet.**
Run-kansio (`~/.varmistin/runs/<id>/`) on pysyvä, muuttumaton totuus: `manifest.json`, `result.json`, `report.md`, `fix-prompt.md`, skenaariot, media, lokit. SQLite on hakemisto ja kirjanpito. Tiedostot elävät ilman tietokantaa; tietokanta ei elä ilman tiedostoja. Mediaa ei tallenneta DB:hen.

**ADR-8: ei omaa agenttiruostoa; fix-prompt syntyy aina, kanban on opt-in.**
Korjaus tehdään sillä agentilla mikä oli työssä (Claude Code, Codex, Hermes) ja kanbanilla. Jokaisesta `bugs`/`failed`-skenaariosta syntyy `fix-prompt.md` automaattisesti (M15). Kanban-kortti luodaan vain `varmistin handoff --kanban`illa tai `auto_kanban: true` -asetuksella; ei automaattista ticketiä (M18). Ei sisäänrakennettua koodausagenttia eikä automergea.

**ADR-9: tulostaksonomia ja prioriteetti ovat samat kuin R1:ssä kanonisella nimistöllä.**
`bugs > blocked > unsupported > blockers > test verdict {failed > inconclusive > passed}`; `skipped`, `superseded`, `generated_not_run` eivät ole testiverdictiä; `in_progress` ei ole lopputulos. Pass vain `passed`. Exit-koodit 0-7 ovat julkinen kontrahti (`11-data-model.md`); tuntematon tila on virhe.

**ADR-10: deploy Hermes-LXC:een, yksi unit ja token-pääsynhallinta.**
`systemd --user varmistin.service` (serve, 127.0.0.1:8789, `Restart=on-failure`, lokit journaldissa). UI/API tailnetiin `tailscale serve --bg --yes --https=8444 8789` (docview on 8443; yksi portti per palvelu). Cronit Hermes-cronista: `pr-poll` 3 min, `gc` päivittäin, yöregressio valinnainen. **Pääsy vaatii tokenin** (`~/.varmistin/auth.yaml`, 0600: token, rooli reader|writer, skoopit, repo-ACL); tailnet on verkkoraja, token on käyttöoikeusraja. Ei käyttäjähallintaa eikä salasanoja.

## 3. Komponentit ja rajapinnat

| Komponentti | Vastuu | Syöte | Tuotos | Tila / DB | Rajapinta |
|---|---|---|---|---|---|
| `config` | `.varmistin.yaml` + `repos.yaml` validointi; `secrets`-nimet (arvot vain secrets-tiedostosta) | repo, `~/.varmistin/secrets/` | normalisoitu config, env-fingerprint | tiedosto | `load(repo)` |
| `repo_analysis` | muutoksen vaikutusalue: diff, reitit, sivut, API:t, komennot, graft | git, tiedostot, scenarios | `ChangeMap` | `runs/<id>/change-map.json` | Python API |
| `scenario_store` | hyväksytyt skenaariot versioineen, ehdotukset | YAML, hyväksyntä | skenaario + hash | repo `.varmistin/scenarios/` + ledger | CLI/UI/MCP |
| `generator` | ehdottaa skenaariot muutokselle ja repolle | ChangeMap, saved, README/AGENTS, malli | ehdokasskenaariot JSON/YAML | `runs/<id>/proposed-scenarios/` | Python API (LLM) |
| `env_provisioner` | build/cache, `/deps`, kontit, `--internal`-verkko, readiness, fixtures, cleanup; `needs_preparation` | config, revision | ympäristö + lokit + fingerprint | Docker / `work/<run_id>` / `environments` | `EnvironmentAdapter` |
| `drivers` | suorittaa skenaarion ja kerää todisteet | skenaario, ympäristö | `CriterionResult[]`, media | `/out` -> `runs/<id>/scenarios/<id>/` | `Driver` |
| `judge` | koneelliset checkit + visio-rubriikki + luokittelu | tulokset, media, rubriikki, mallit | outcome per kriteeri/skenaario | `result.json` | Python API |
| `evidence` | manifesti, redaktio, hashit, retentio, fix-prompt | kaikki tulokset | `manifest.json`, `result.json`, `report.md`, `fix-prompt.md`, media | `runs/<id>/` | Python API |
| `ledger` | indeksi, jono, tilat, kustannus, handoffit, events | run-tapahtumat | SQLite-rivit | `~/.varmistin/ledger.db` | Python API + HTTP |
| `llm_client` | yksi portti malleihin, data_class, budjetti, audit | pyyntö + data_class | vastaus + tokenit/kustannus | `audit.jsonl` | Python API |
| `reporter` | konsoli, md, JSON, PR-kommentti (päivitetään vaiheittain) | run-kansio | raportit, kommentti | `runs/<id>`, stdout | CLI, HTTP |
| `handoff` | fix-prompt, kanban, PR, markdown | bugs/failed | kortti/kommentti/teksti | `ledger.handoffs` | CLI/UI/MCP |
| `auth` | tokenit, roolit, skoopit, repo-ACL | auth.yaml | 401/403-päätös | `auth.yaml` | `serve` middleware |
| `triggers` | local, PR-poller, cron, MCP, UI | komento/eventti | `queued` run-rivi | `ledger.runs` | CLI, HTTP, MCP |
| `serve` + `ui` | Runs, Run detail, Scenarios, Handoffs; JSON-API | ledger + tiedostot | HTML/JSON | 127.0.0.1:8789 | HTTP + token |

Protokollat: `Driver` (3 metodia yllä); `EnvironmentAdapter`: `build(config, revision) -> Environment`, `start(env) -> ReadyReport`, `cleanup(env, keep_on_fail)`. v1: vain `DockerAdapter` (service/command). Ei plugin-latausta, ei dynaamista rekisteriä.

## 4. Yksi ajo: `varmistin verify` (kanoniset vaiheet)

| Vaihe | Mitä tehdään | Tuotos |
|---|---|---|
| queued | jono, lukot, KILL-tarkistus | claim |
| inspecting | revision (git sha + dirty patch sha256 + untracked), config-validointi, env-fingerprint, `environments`-tila | revision, fingerprint |
| preparing | image build/cache tarvittaessa, `--internal`-verkko, servicet, app, ready, fixtures | ready tai `blocked` |
| generating | ChangeMap, saved + proposed skenaariot, lint | skenaariojoukko |
| testing | skenaariot ajureilla: kuvat, video, trace, http, lokit, per-scenario evidence | CriterionResult[] |
| aggregating | koneelliset + visio-judge, luokittelu, prioriteetti, flake-uusinta | outcome |
| publishing | manifest/result/report/fix-prompt, PR-kommentti (PATCH), ilmoitus | valmis run |

Triggeri luo rivin tilaan `queued`. Jokainen vaihe kirjaa `started_at`, `finished_at` ja `run_events`-rivin; PR-kommenttia päivitetään joka vaiheessa (M4). Virhe pysäyttää ajon turvallisesti: `blocked` (suoritus/setup/infra), `blockers` (edellytys) tai `failed` (luokittelematon), ei koskaan `passed`. Lopputilat: `superseded` (uusi head tai `varmistin stop`), `skipped`, `generated_not_run`.

## 5. R1-vaatimuskartoitus

| Vaatimus | Ratkaisu | Missä |
|---|---|---|
| M1 | uusi PR-kommentti rivin alussa, ei koodiblokissa eikä thread-vastauksessa; yksi ajo per kommentti; muokkaus ei käynnistä uutta | D5 §2 |
| M2 | auto-run PR:n avautuessa vain valintasääntöjen mukaan; draft, bot, suljettu, yhdistetty, **julkinen repo** ja fork ohitetaan | D5 §2 |
| M3 | auto-ajo enintään kerran per PR; testatun commitin push ei käynnistä uutta; uusi ajo vain komennolla | D5 §2 |
| M4 | kanoniset vaiheet `queued..publishing`, `run_events`, API; yksi PR-kommentti PATCHataan joka vaiheessa | D2 §7, §4 |
| M5 | ≤ 1 aktiivinen ajo per `(repo, head)`; **uusi head** supersedeaa vanhan; sama head vastaa "already testing" eikä luo ajoa | D2 §8.6 |
| M6 | yksi tulos suljetusta R1-joukosta per run ja skenaario, koneellisesti luettavana | D2 §3-4 |
| M7 | prioriteetti `bugs > blocked > unsupported > blockers > test verdict {failed > inconclusive > passed}`; property-testi | D2 §3, §8.8 |
| M8 | skipped, inconclusive, blocked, blockers, superseded, failed eivät kasvata pass-prosenttia | D2 §3, §8.7 |
| M9 | `.varmistin.yaml`: pakollinen `setup`, `start`/`ready` servicessä, `machine` S/M/L, `secrets` nimet; puuttuva setup hylkää | D4 §1 |
| M10 | setup vain image-buildissa; jokainen ajo alkaa valmiista kuvasta + `/deps` + repo-overlaysta; setup-ajoja per run 0 (laskuritesti) | D4 §2, §5 |
| M11 | fingerprintin muutos -> `needs_preparation`; verify palauttaa 5 eikä aja ennen `env build`ia | D2 §8.12, D4 §3 |
| M12 | per-skenaario todisteet: kuvat, `video.webm`, `video-short.webm`, `trace.zip`, `http/*.json`, lokit; ajurikohtainen todistetaulukko | D2 §6 |
| M13 | ≥ 8 merkin `secrets`-arvot redaktoidaan (lokit, report, manifest, result.json, http, PR, handoff); kuvia/videota ei redaktoida ja siitä varoitetaan; mask_selectors; canary-testi | R4 §3, D2 §6 |
| M14 | todisteet vaativat tokenin (rooli/skooppi/repo-ACL), 403 ilman; ei todistetiedostoja PR-kommenttiin | D5 §6 |
| M15 | `fix-prompt.md` syntyy automaattisesti jokaisesta bugs/failed-skenaariosta; valituista havainnoista handoff-markdown | D5 §4 |
| M16 | reader/writer-roolit, skoopit (run:read/run:write/evidence:read/logs:read), repo-ACL, gh repo-write -tarkistus; ei laskutusroolia | D5 §6, §2 |
| M17 | ei check runia eikä commit statusta, ei merge-estoa; testi 0 check runia | D5 §2; testi |
| M18 | ei automaattisia ticketeitä eikä hylkäystä; skip-kommentti: syyt, arvioidut commitit, "No Verify tests were run."; kanban vain opt-in | D5 §2, §4 |
| M19 | stop vain CLI/UI:n run-näkymästä -> `superseded`; kommentin muokkaus/poisto ei muuta tilaa (testi) | D5 §1, §2 |
| M20 | local-run ilman pushia ja agentin kautta (CLI/MCP); sama taksonomia ja todistepaketti | D5 §1, §3 |
| I1 | kaikki komponentit LXC:ssä; sandbox `--internal`, ei egressiä testivaiheessa; LLM-kutsut hostilta | D4, R4 |
| I2 | generointi, suoritus ja luokittelu erillisinä vaiheina; trace-tunniste tuloksissa | D3 |
| I3 | local-run ja CLI-ajuri ilman git-alustaa; sama kontrahti | D4, D5 |
| I4 | JSON-API ajoille, tuloksille, todisteille, lokeille; token-skoopit; ei julkista jakolinkkiä | D5 §6 |
| I5 | LLM ei näe selväkielisiä salaisuuksia koskaan; untrusted app-koodi saa vain omat `TEST_*`-arvonsa; runner saa vain skenaarion tarvitsemat `{{secret:*}}`-arvot stdin-kanavalla (ei ympäristöön); redaktio | R4 §3 |
| I6 | valinnainen merge-gate ei v1:een; myöhemmin `--gate` julkaisee check statusin vain päällä | D5 §9 |
| I7 | budjetti ja kustannus per run ja skenaario; ylitys katkaisee ja säilyttää valmiit tulokset | D3 §6, R4 §5 |
| I8 | retentio konfiguroitava; `gc` poistaa median ajastetusti; mediakiintiö 10 GB LRU; manifesti ja hashit jäävät | D2 §9, R4 §6 |
| S1-S6 | ei kopioida: laskutus, SaaS, analytiikka, alusta-UI, toimittajan mallireititys, review harness | - |

## 6. Rajaukset ja pienin kokonaisuus

Ei SaaS-ympäristöä, ei monen käyttäjän roolihallintaa (reader/writer-token riittää), ei laskutusta, ei automaattista mergeä, ei olemassa olevien testien korvaamista, ei omaa koodausagenttia, ei mobiilisovelluksia, ei Proxmoxia, ei dynaamista selain-healia.

**V1:n kattavuus:** web-sovellukset, HTTP-API:t ja CLI/skriptityöt, jotka saadaan Dockeriin. Laite/ESP32 on v1:ssä vain build/CLI-taso ilman flashausta, sarjaporttia tai laiteajuria; se on jatkokortti. "Kaikki koodityö" tarkoittaa tässä kaikkea ajettavaa, ei laiteohjelman polttoa.

**Pienin kokonaisuus (M-listalla):** välttämättömiä ovat CLI + core, Docker-sandbox (service + command), browser-ajuri ja evidence, ledger + result-kontrahti, PR-poller (M1-M3), auth/ACL (M14, M16), fix-prompt (M15), ympäristön tila (M9-M11). Brief vaatii lisäksi HTTP- ja CLI-ajurit (eivät R1:n M-listalla). V1:stä voi pudottaa ja silti M-listalla pärjätä: web-UI, MCP, approve-työnkulku, kanban-kortti (opt-in parannus, ei M18:n ticket), Matrix-ilmoitukset, visio-judge (visiokriteerit jäisivät `inconclusive`iksi), gc/kiintiöt ja kustannus-/audit-kerros (I7, I8). Ne pidetään, koska ne tuovat käyttöarvoa ja parannuksia, mutta niitä ei perustella M-vaatimuksilla. PR-poller ei ole pudotettavissa.

## 7. Varmistus itselle

(1) yksikkötestit skeemoille, prioriteetille, redaktiolle ja exit-koodeille; (2) invarianttitestit (D2 §8) mukaan lukien "ei passia ilman todistetta", "blocked ei ole pass", "setup-ajoja per run 0", "needs_preparation estää ajon", "sama head ei luo toista ajoa", "auth 403 ilman oikeutta"; (3) 12-bugin benchmark ja mittaus (`15-evaluation-and-cv.md`). Ennen benchmarkia ei väitetä lukuja.
