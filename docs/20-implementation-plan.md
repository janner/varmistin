# 20 Toteutussuunnitelma: Varmistin v1

Lähtö: tutkimus `01-04`, design `10-15`. Tämä on suunnitelma, ei lupaus tuloksista. Aika-arviot ovat työpäiviä puolen päivän tarkkuudella yhdelle tekijälle.

## 1. Scope v1

Varmistin generoi koodimuutoksesta käyttäjäpolut, ajaa ne eristetyssä Docker-sandboxissa (selain, HTTP, CLI), tuomitsee todisteilla (kuva, video, trace, loki, HTTP) ja tuottaa jokaisesta bugista fix-promptin + valinnaisen kanban-handoffin. Käyttö: local-run, PR-kommentti, cron, MCP, UI.
**Kattaa:** web-sovellukset, HTTP-API:t ja CLI/skriptityöt, jotka saadaan Dockeriin. **Ei v1:ssä:** laiteohjelman flashausta, sarjaporttia, mobiiliajuria, SaaS:ia, monen käyttäjän roolihallintaa (vain reader/writer-token), laskutusta, automergea, Proxmox-lanea, omaa koodausagenttia, olemassa olevien testien korvaamista. LLM-kutsut (generointi, visio) menevät OpenRouteriin; ilman cloudia visio on `inconclusive`.

Vaatimuskartoitus: `10-architecture.md` §5 (M1-M20, I1-I8, S1-S6).

## 2. Vaiheet

### Vaihe 0: Walking skeleton ja demo-kauppa (2,5 pv)

Tavoite: yksi ajo, yksi skenaario, yksi bugi kiinni, todisteet per skenaario ja exit-koodi ulos. Ei Dockeria eikä LLM:ää.

- **Demo:** Astro + SQLite -kauppa (`demo/shop`): kirjautuminen, ostoskori, kuponki SAVE20, tilausvahvistus; kaksi bugihaaraa: charge 100 ja reload-kadotus. Valinta Astro (sama kuin web-pilot).
- **Dev-poikkeus:** demo ajetaan `varmistin verify --dev-local`illa isännällä vaiheen 0 aikana; ei salaisuuksia, ei ulkoverkkoa, varoitus tulosteessa ja manifestissa. Vaihe 1 poistaa poikkeuksen; web/PR-koodi ei käytä sitä koskaan.
- **Repo-runko:** AGENTS.md, README, PREMISE, Makefile (`check`, `test`, `lint`, `run`, `claims`, `converge`, `cold-run`), `claims.toml` (skenaarioiden lkm, outcome-enum-versio, evidence-hashit), `.github/workflows/ci.yml` (GitHub-hosted: lint + test + claims; ei sisäverkkoa), `scripts/converge.sh`.
- **Paketti:** `varmistin` (config, ledger SQLite, scenario schema, browser-ajuri, evidence writer, CLI, result/evidence). Playwright Python 1.66.1 + Chromium 1248 pinnattu runner-vaatimuksiin.
- **Evidence:** per-skenaario kansio `scenarios/<id>/{screenshots,video.webm,trace.zip,logs,http}`; `result.json` ja `manifest.json` D2:n mukaan; oikea exit-koodi.

EARS:
- WHEN `varmistin verify --json` ajaa bugihaaralle THEN exit SHALL olla 2 (`bugs`) ja E2:n evidence-kansio SHALL sisältää kuvakaappauksen, `video.webm`in ja `trace.zip`in.
- WHEN sama ajo tehdään puhtaalle haaralle THEN exit SHALL olla 0 (`passed`) ja kaikki kriteerit `passed`.
- WHEN kriteeriltä puuttuu evidence THEN outcome SHALL olla `inconclusive`, ei `passed`.

Exit: `make converge` vihreä; kaksi ajoa ja evidence-kansiot; `.varmistin/scenarios/checkout-save20.yaml`; CI vihreä.

### Vaihe 1: Docker-sandbox ja ympäristöreseptit (2 pv)

Tavoite: sama ajo toimii Docker-sandboxissa kahdessa eri repotyypissä; ei host-ajoa, ei ulkoverkkoa testivaiheessa.

- `.varmistin.yaml`: pakollinen `setup`, `mode: service|command`, `machine S|M|L` (S=1/1, M=2/2, L=3/4), `secrets` (nimet), start/ready/fixtures.
- `varmistin env build` (riippuvuudet `/deps`, repo `/app:ro`, symlinkit), `env test` (build/start/ready/fixtures + selftest R4:n probe-taulukko), `environments`-taulu ja `needs_preparation` (verify exit 5).
- Docker-provisioner: `--internal`-verkko, app + servicet + runner (Playwright 1.66.1, Chromium 1248, ffmpeg), ei portteja, ei docker.sockia, `--user 10001`, `--read-only`, cap-drop.
- `mode: command`: `docker exec` app-kontissa CLI-askelille; service: browser/http runnerissa.
- `mode`-reseptit: demo-kauppa (Astro) ja private CLI/API pilot (compose) tai web-pilot. Poista `--dev-local` demo-ajosta; siirrä se Dockeriin.

EARS:
- WHEN `varmistin env test` ajaa THEN se SHALL tulostaa vaiheajat ja `READY`; setup-komentoja ei SHALL ajaa kuin buildissa (laskuri 0/run).
- WHEN lockfile muuttuu THEN `verify` SHALL palauttaa 5 (`needs_preparation`) eikä ajaa ennen `env build`ia.
- WHEN selftest yrittää 192.0.2.1:een, 198.51.100.1:8080:aan tai 169.254.169.254:ään testivaiheessa THEN yritys SHALL epäonnistua; yksikin vuoto = `blocked`.
- WHEN sama ajo toistetaan muuttamattomalla lockfilella THEN image-build SHALL olla cache-osuma ja lämmin ajo SHALL olla < 60 s.

Exit: env test vihreä demo-kaupalle ja yhdelle oikealle repolle; selftest-raportti; `--dev-local` poissa.

### Vaihe 2: Generointi, kirjasto ja tuomio (2,5 pv)

Tavoite: muutos -> skenaarioehdotus -> ajo -> todisteellinen tuomio ilman käsin kirjoitettua skenaariota.

- ChangeMap (diff, reitit, graft, README/AGENTS, tests); ajurin valinta browser/http/cli.
- Generator (LLM + JSON-schema + lint L1-L8 + yksi korjauskierros); proposed-skenaariot ajetaan samassa ajossa; `scenarios approve` kirjastoon.
- Judge: koneelliset ensin; visio vain visual-kriteereille, evidence-validointi, `mask_selectors` pakollinen salaisuuksille, kirjautumiskuvat kielletty visiolta; luokittelu, flake-uusinta (`flaky` + `inconclusive`), prioriteetti.
- `fix-prompt.md` automaattisesti jokaisesta `bugs`/`failed`-skenaariosta; llm_client audit + per-run/kk-budjetit; kustannuslaskenta.

EARS:
- WHEN diff muuttaa kuponkilogiikkaa demo-kaupassa THEN generoitu skenaario SHALL osua E2:een; ajo SHALL olla `bugs` bugihaaralla ja `passed` puhtaalla.
- WHEN judge antaa `passed` ilman evidence-tiedostoa THEN validator SHALL hylätä sen ja kriteeri SHALL olla `inconclusive`.
- WHEN epäonnistunut skenaario läpäisee uusinnan THEN outcome SHALL olla `inconclusive` ja `flaky: true`, ei `passed`.
- WHEN kustannus ylittää per-run-budjetin THEN loput kriteerit SHALL olla `inconclusive`.

Exit: generoitu skenaario ≥ 1 ja hyväksytty; invarianttitestit vihreitä; audit-loki kirjaa tokenit/kustannuksen.

### Vaihe 3: Palvelu, auth, triggerit ja handoff (2 pv)

Tavoite: Varmistin on agentin, PR:n ja käyttäjän käytettävissä.

- `varmistin serve` + JSON-API; `auth.yaml`: tokenit, reader/writer, skoopit, repo-ACL, 401/403-testit.
- `pr-poll` + Hermes-cron (3 min): komentotriggeri, auto-run private-repoille (draft/bot/closed/merged/public/fork ohitettu), yhden kommentin PATCH jokaisessa vaiheessa, sama head "already testing", uusi head supersedeaa, skip-kommentti, `stop -> superseded`.
- MCP-palvelin + rekisteröinti (Hermes, Claude Code, Codex).
- `handoff --kanban` opt-in; AGENTS.md-sääntö + Hermes-skill `varmistin`; Matrix-ilmoitus tilan muutoksesta; cronit (gc, yöregressio valinnainen).

EARS:
- WHEN PR avataan valintasääntöjen mukaan ja auto_run on päällä THEN syntyy yksi ajo ja yhtä kommenttia SHALL päivittää jokaisessa D2:n vaiheessa.
- WHEN sama head saa uuden komennon THEN uutta runia ei SHALL syntyä (vastaus "already testing"); WHEN uusi head tulee THEN vanha SHALL olla `superseded`.
- WHEN reader-token ilman repoa pyytää evidenceä THEN vastaus SHALL olla 403; writer + repo SHALL olla 200.
- WHEN bug-skenaariosta kutsutaan `varmistin handoff --kanban` THEN kortti SHALL sisältää repro, expected/observed, revision ja evidence-polut.

Exit: oikea PR saa kommentin; token-testit vihreitä; kanban-kortti syntyy; `varmistin_verify` toimii MCP:n kautta.

### Vaihe 4: UI ja oikeat pilottirepot (1,5 pv)

Tavoite: todisteet näkyvät ihmiselle ja järjestelmä kestää oikeat repot.

- UI (Runs, Run detail, Scenarios, Handoffs) tailnetissa token-kirjautumisella; video + video-short, kuvat, trace, HTTP-loki, fix-prompt, stop, kanban-nappi.
- Pilottiajot Dockerissa: demo-kauppa, private CLI/API pilot, web-pilot (haku/tuote/tarjouspyyntö), private firmware/CLI pilot CLI (build/commands, ei flashausta).
- Vikakorjaukset; ajat, kustannukset ja blocked-syyt talteen.

EARS:
- WHEN run avataan UI:ssa THEN kuvat, video, expected vs observed ja fix-prompt-nappi SHALL näkyä yhdellä sivulla.
- WHEN ajetaan jokainen kolmesta oikeasta reposta THEN tuloksella SHALL olla evidence ja mahdolliset blocked-syyt kirjattuna.
- WHEN puhtaan baselinen ajo toistetaan THEN outcome SHALL olla `passed`, ei `bugs`/`blocked` ilman todistetta.

Exit: 3 oikeaa repoa ajettu; run-kansiot ja raportit; UI toimii.

### Vaihe 5: Benchmark, julkaisu ja CV-todisteet (2 pv)

- 12 bugipatchia + puhdas baseline (D6 §1); generaattori ajaa jokaiselle patchille samalla putkella; generoidut skenaariot jäädytetään ennen ajoja; 2 kierrosta; mittausraportti JSON/CSV; coverage ja detection erikseen; CV-luku `__/12`.
- README englanniksi, arkkitehtuurikuva, 2 min demo, blogiluonnos; CV-bulletit täytetään vain mitatuilla luvuilla; riippumaton katselmus.

EARS:
- WHEN benchmark ajetaan THEN jokaiselle patchille SHALL kirjautua generoidut skenaariot, coverage, outcome, aika, tokenit ja kustannus.
- WHEN jokin tavoite ei täyty THEN raportti SHALL sanoa sen eikä CV-väite SHALL jäädä kirjoittamatta.
- WHEN julkaistaan THEN repossa ei SHALL olla yksityistä koodia, salaisuuksia eikä tuotantodataa; julkaisulupa SHALL olla Jannelta.

Exit: `result.json` + mittausraportti; tavoitteet joko täyttyvät tai ero kirjattu; julkaisulupa.

**Aikayhteenveto:** vaiheet 0-5 = 12,5 työpäivää + 2 pv puskuri. Ilman UI:ta ja MCP:tä noin 11,5 pv. Aika on arvio, ei sitoumus; jokainen vaihe on itsenäisesti hyödyllinen.

## 3. Tiedostorakenne ja omistajuus

```
~/varmistin/
  src/varmistin/{cli,config,ledger,scenario,repo_analysis,generator,provisioner,drivers/{browser,http,cli},
                 judge,llm_client,evidence,reporter,handoff,auth,triggers,serve}.py
  schema/{scenario.v1,result.v1,manifest.v1}.json
  demo/shop/                      # julkinen demo-kauppa + bugipatchit
  benchmark/                      # 12 patchia, generoidut skenaariot, tulokset
  tests/
  docs/
```
Yksi kirjoittaja per tiedosto vaiheessa; jaetut tiedostot (`schema/`, `result`-kontrahti) jäädytetään vaiheen 0 lopussa ja muutetaan vain migraatiolla.

## 4. Riskit ja stopperit

| # | Riski | P×V | Varasuunnitelma / stop if |
|---|---|---|---|
| 1 | web-pilotin web-ympäristö ei käynnisty ilman Cloudflare/Sanity-salaisuuksia | K×K | Pilotti alkaa demo-kaupalla ja private CLI pilotlla; web-pilotti testiarvoilla. Stop if > 1 pv ilman readyä. |
| 2 | Visio-judge tai generoiva malli tekee väärän passin | K×K | Koneellinen assertio ensin; evidence-validointi; inconclusive-oletus; benchmark. Stop if false pass > 0 eikä korjaus ole rakenteellinen. |
| 3 | Docker `--internal` ei toimi tässä LXC:ssä odotetusti | M×K | Yhden kontin `--network none` + runner samassa nimiavaruudessa. Testi vaiheessa 1. |
| 4 | LLM-konteksti/kustannus räjähtää isosta reposta | M×K | 50k tokenin katto, graft/grep-kartta, vain muuttuneet tiedostot; budjetti katkaisee. |
| 5 | OpenRouter-yhteys katkeaa | M×K | Visiokriteerit `inconclusive`; generointi pysähtyy ja kertoo syyn; ei hiljaista pudotusta paikalliseen huonompaan malliin. |
| 6 | Skooppi paisuu (UI, MCP, Proxmox, moniajurit) | K×K | Vaiheportit; Proxmox ei v1:een; UI ja MCP viimeisinä, pudotettavissa. |
| 7 | Salaisuus tai tuotantodata päätyy kuvaan, lokiin tai malliin | M×K | Ei host-ajoa; synteettinen data; `mask_selectors` pakollinen; runner saa salaisuudet vain stdin-kanavalla; redaktio; canary; selftest. |
| 8 | Levy täyttyy mediasta | K×M | 300 Mt/ajo -katto, 30/90 pv retentio, 10 GB mediakiintiö LRU, gc, 5 GB vapaata ennen ajoa. |
| 9 | Aikataulu venyy työnhaun takia | K×M | Vaiheet 0-2 ovat jo käyttökelpoinen työkalu; UI/MCP/benchmark voivat odottaa. Stop if kaksi viikkoa ilman etenemistä. |

## 5. Päätökset (vahvistettu 23.12.2026, "oletukset ok")

1. **Julkinen repo MIT-lisenssillä?** Suositus: kyllä. Demo ja benchmark julkaistaan; yksityiset pilottireseptit ja sisäiset pilotit jäävät yksityisiksi. Jos ei, CV-väite perustuu sisäiseen mittaukseen eikä "kuka vain voi ajaa uudelleen" -väitettä esitetä.
2. **Pilottijärjestys?** Suositus: demo-kauppa -> private CLI/API pilot -> web-pilot -> private firmware/CLI pilot CLI. Jos web-pilotti ensin, lisää 0,5-1 pv ympäristön testaukseen.
3. **Autonomian oletukset?** Suositus: auto-run PR:n avautuessa päälle private-repoille; auto-handoff kanbanille pois (fix-prompt syntyy aina), kunnes 20 ensimmäistä bugia on katsottu käsin.

## 6. Definition of done (koko projekti)

Ennen kuin Varmistinta käytetään oikeissa repoissa tai siitä kirjoitetaan CV:hen:
1. Vaiheet 0-2 exit-kriteerit täyttyvät ja invarianttitestit (D2 §8) ovat vihreitä, mukaan lukien auth 403, setup 0/run, needs_preparation ja sama head -testi.
2. Benchmark: kattavuus 12/12, havaitsemisaste ≥ 10/12, false pass = 0, puhdas baseline passed molemmilla kierroksilla, kustannus < 0,05 EUR/ajo (tai ero raportoitu).
3. Kolme oikeaa repoa ajettu Dockerissa; jokaisella tuloksella evidence; blocked-syyt kirjattu.
4. Riippumaton katselmus `Verdict: OK`; kriittiset fixit tehty.
5. Turva- ja salaisuuskatselmus (R4 §7) läpäisty; ei tuotantodataa evidenceen; canary-testi vihreä.
6. Hermes-skill `varmistin`, AGENTS.md-sääntö ja cronit asennettu; UI toimii tailnetissa tokenilla.
7. Julkinen (tai sisäinen) demo + mittausraportti + README; CV-rivit täytetty vain mitatuilla luvuilla.

## 7. Jatkokortit (vasta hyväksynnän jälkeen)

Jokaiselle vaiheelle yksi toteutuskortti (assignee: coder) + kunkin vaiheen lopussa katselmus (reviewer). Ei luoda nyt.
