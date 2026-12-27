# 13 Ajoympäristö, sandbox-resepti ja elinkaari

Tavoite: minkä tahansa meidän repon sovellus käynnistyy toistettavasti, eristetysti ja nopeasti. Toinen ajo samalla ympäristöllä on nopeampi. Kaikki koodin suoritus on Docker-sandboxissa; ei host-ajoa.

## 1. Resepti: `.varmistin.yaml` (committed repoon)

```yaml
version: 1
repo: demo-web
handoff: { kanban_board: turun-mainostuote, assignee: coder, auto_kanban: false }
environment:
  kind: docker                  # v1: vain docker
  mode: service                 # service (web/API) | command (CLI)
  machine: S                    # S = 1 CPU / 1 Gt, M = 2 CPU / 2 Gt, L = 3 CPU / 4 Gt (LXC:n rajoissa)
  image: node:24-bookworm-slim
  build: { dockerfile: .varmistin/Dockerfile }   # valinnainen
  setup: ["pnpm install --frozen-lockfile"]      # PAKOLLINEN (voi olla []); ajetaan vain image-buildissa
  services:
    - name: db
      image: postgres:16-alpine
      env: { POSTGRES_PASSWORD: varmistin, POSTGRES_DB: test }
      healthcheck: ["pg_isready", "-U", "postgres"]
  start: ["pnpm --filter @demo/web exec astro dev --host 0.0.0.0 --port 4321"]
  ready: { url: "http://app:4321/", timeout_s: 90 }   # nimi ratkeaa internal-verkossa
  secrets: [TEST_LOGIN]          # vain nimet; arvot ~/.varmistin/secrets/<repo>.env (0600)
  fixtures: { command: "pnpm --filter @demo/import seed-fixture", reset_per_run: true }
  limits: { memory_mb: 1024, cpus: 1, pids: 128 }   # ylikirjoittaa machine-oletuksen
scenarios_dir: .varmistin/scenarios
```

Säännöt: `setup` on pakollinen avain; `ready` ja `start` vaaditaan `mode: service`ssa, ei `command`ssa. `machine` S/M/L on nimellinen koko; koska LXC:ssä on 3 vCPU / 16 Gt, S=1/1, M=2/2, L=3/4 (dokumentoitu poikkeama, ei 4/8). Tuntematon kenttä = virhe (5). Salaisuuksien arvot tulevat vain `~/.varmistin/secrets/<repo>.env`-tiedostosta; `.varmistin.yaml`issa on vain nimet.

## 2. Docker-provisioner (ainoa ympäristötyyppi v1:ssä)

1. **Build/cache:** `varmistin env build` rakentaa reposkohtaisen sovelluskuvan `varmistin-app-<repo>:<fingerprint>`: pohjakuva + `Dockerfile` + **riippuvuuskerros**. Riippuvuuskerros asennetaan `/deps`-hakemistoon: Node-projekteissa kopioidaan `package.json` + lockfile `build`-kontekstiin ja ajetaan `pnpm install` (tai `npm ci --ignore-scripts` oletus), Pythonissa `uv sync` -tyyliin `requirements`/`pyproject` → `/deps/venv`. Cache-avain = env fingerprint. Runnerille oma kuva `varmistin-runner:1` (Python + Playwright 1.66.1 + Chromium 1248 + ffmpeg).
2. **Repo per run:** `git archive <revision>` + dirty patch puretaan isännällä `work/<run_id>/app`-hakemistoon. Node-projektissa isäntä tekee sinne symlinkin `app/node_modules -> /deps/node_modules` (tai jättää sen pois ja käyttää `NODE_PATH=/deps/node_modules`); Python-projektissa entrypoint asettaa `PATH=/deps/venv/bin:$PATH` ja `PYTHONPATH=/deps/venv/lib/python3.13/site-packages`. Vasta valmis hakemisto mountataan konttiin read-onlyna `-v .../work/<run_id>/app:/app:ro` (symlinkki on jo luotu isännällä, joten read-only-mounttiin ei kirjoiteta). Testi: muuttamaton lockfile → `env build` cache-osuma; pnpm-projekti ja venv-projekti käynnistyvät `/app:ro`-mountista ilman setup-komentoa.
3. **Per-run verkko:** `docker network create --internal varmistin-<run_id>`; app, `services` ja runner liittyvät tähän. Ei ulkoverkkoa, ei julkaistuja portteja. Yhden kontin tapaus: `--network none` appille ja runner `--network container:app`.
4. **Moodi service:** app-kontti (`--name app`) käynnistyy `start`-komennolla; servicet healthcheckeilla; runner-kontti ajaa `ready.url`-probon `http://app:<port>/` (2xx tai TCP), sitten fixtures-komennon `docker exec`illä app-kontissa, sitten skenaariot. Browser/HTTP-ajurit ajetaan runner-kontissa; runner kirjoittaa median ja `runner-result.json`in `/out`iin.
5. **Moodi command (CLI-repot):** ei start/readya. Jokainen `cli`-ajurin `run`-askel ajetaan `docker exec`illä app-kontissa (user 10001, internal-verkossa); exit-koodi, stdout/stderr ja `out`-tiedostot kerätään hostille. HTTP-ajuria tarvitseva repo käyttää service-moodia.
6. **Kontin asetukset:** `--user 10001:10001 --read-only --tmpfs /tmp --cap-drop ALL --security-opt no-new-privileges --memory <machine> --cpus <machine> --pids-limit 128`. Ei `docker.sock`, ei `/`-mounttia, ei `--privileged`. `/out` mountataan vain runnerille; app-kontti ei kirjoita isännälle.
7. **Valmistumisjärjestys ja aikakatkaisut:** services healthcheck (60 s) -> start -> ready (90 s) -> fixtures (60 s). Jokainen askel kirjaa keston manifestiin.
8. **Siivous:** `finally`: kontit stop+rm, verkko rm, volume rm ellei `keep_on_fail`; `work/<run_id>` poistetaan.
9. **Dev-poikkeus (vain vaihe 0):** demo-kaupan walking skeleton voidaan ajaa `--dev-local`-lipulla isännällä ilman Dockeria, koska salaisuuksia eikä ulkoverkkoa ei ole. Poikkeus poistuu vaiheessa 1; web- ja PR-koodi eivät koskaan käytä sitä. `--dev-local` tulostaa varoituksen ja kirjaa poikkeuksen manifestiin.

## 3. Ympäristön tila ja `needs_preparation`

`environments`-taulu (D2 §7): `fingerprint` = sha256 kanonisoidusta ympäristölohkosta (ilman salaisuuksia) + Dockerfilen hash + base-imagedigest + lockfile-hashit + setup-komennot + machine. `env build` → `ready`; epäonnistunut build → `failed`. Kun `.varmistin.yaml`, lockfile tai Dockerfile muuttuu siten, että fingerprint vaihtuu, vanha ready-rivi ei enää täsmää: tila on `needs_preparation`. `varmistin verify` tarkistaa tämän ennen ajoa ja palauttaa 5 viestillä "environment needs preparation: aja varmistin env build" (myös tilassa `failed`: "environment build failed"). Invarinttitesti: muuta lockfilea -> verify ei aja, `env test` sanoo saman.

## 4. Elinkaari (kanoniset vaiheet, sama kuin R1 M4)

`queued -> inspecting -> preparing -> generating -> testing -> aggregating -> publishing -> done`

| Vaihe | Mitä tehdään | Vaiheen lopputulos |
|---|---|---|
| queued | odottaa vuoroa (1 rinnakkainen ajo) | claim |
| inspecting | repo, diff, revision hash, env fingerprint, tila | revision + fingerprint |
| preparing | image build/cache tarvittaessa **preparing-ali-vaiheena** (ei oma kanoninen vaihe; kirjataan `preparing.build`-eventtinä), `--internal`-verkko, kontit, start/ready/fixtures | ready tai `blocked` |
| generating | ChangeMap, skenaariovalinta + generator | scenariojoukko |
| testing | skenaariot ajureilla, evidence | per-scenario resultit |
| aggregating | judge, luokittelu, prioriteetti, flake-uusinta | outcome |
| publishing | manifest/result/report, PR-kommentti, ilmoitus, fix-prompt | valmis run |

Erilliset lopputilat: `superseded` (uusi head tai `varmistin stop`), `skipped` (ei skenaarioita), `generated_not_run` (generoitiin, ei ajettu), `blocked` (preparing kaatui). `needs_preparation` on ympäristön tila, ei ajon vaihe.

## 5. Snapshotin uudelleenkäyttö

Build-kuva + `/deps`-kerros jäävät Dockerin cacheen ja `env/<repo>/<fingerprint>/meta.json`iin. Uusi ajo samalla fingerprintillä ei rakenna eikä asenna mitään: `setup`-ajoja per run = 0. DB-fixturen pohjasnapshot (pg_dump tai volume) lisätään myöhemmin, kun mitattu hyöty on suurempi kuin monimutkaisuus. Per-run data on aina tuore: jokainen ajo saa uuden tietokannan ja fixtures-seedin.

## 6. Reseptin teko uudelle repolle (tavoite 10 min)

1. Lue README, AGENTS.md, `package.json`/`pyproject.toml`, Dockerfile, testikomennot.
2. Kirjoita `.varmistin.yaml`: mode, image, setup, start/ready (service), secrets, fixtures.
3. `varmistin env test` -> build/start/ready/fixtures + selftest, tulostaa vaiheajat ja lokien hännät.
4. Yleiset virheet: `ready.url` väärä nimi/portti; palvelin kuuntelee `127.0.0.1` eikä `0.0.0.0`; `secrets`-nimi puuttuu; fixtures tarvitsee verkon; lockfile puuttuu; `pnpm` asennettu `/deps`iin mutta `NODE_PATH` puuttuu.

Esimerkit:
- **Web (Astro-tyyppinen):** Astro `dev` + wrangler-env testiarvoilla; Sanity korvataan fixture-datalla; DB/service vain jos sovellus sitä tarvitsee; `secrets: [TEST_LOGIN]` jos kirjautuminen testataan.
- **CLI (CLI-tyyppinen):** `mode: command`, `driver: cli`; ei start/readya; fixtures = testidatahakemisto; checkit exit + tuotostiedostot.

## 7. Failure taxonomy -> D2:n taksonomia

| Tapahtuma | Tulos | Näyttö ihmiselle |
|---|---|---|
| schema/config-virhe | exit 5, ei runia | virheviesti + rivi |
| ympäristö `needs_preparation` | exit 5, ei runia | fingerprint + `env build`-ohje |
| `env build` (erillinen komento) kaatuu | exit 5, ei runia | build-loki |
| preparing-vaiheen automaattinen build kaatuu | `blocked` (run on jo olemassa); ympäristön tila `failed` | `logs/build.log`, `preparing.build`; seuraava verify -> exit 5, kunnes `env build` onnistuu |
| start/ready timeout | `blocked` | kontin lokit, healthcheck |
| fixtures/seed kaatuu | `blocked` | seed-loki |
| skenaario tarvitsee puuttuvan `TEST_*`-nimen | `blockers` | puuttuva nimi + ohje |
| ilmiö vaatii pidemmän ajan kuin budjetti | `unsupported` | miksi ja raja |

## 8. Kovat rajat

Ei koskaan: host-ajo oikealle repolle (vain vaiheen 0 demo-dev-poikkeus), host-mount `/`, `docker.sock`, `--privileged`, tuotantotunnus, oikea tuotantotietokanta, egress testivaiheessa, salaisuuksien tulostaminen lokiin. Nämä tarkistetaan koodissa ja `env test`in selftestissä (R4 §2 probe-taulukko).

## 9. Suorituskyky ja rajat (R3)

Yksi web-skenaario ~3 s ja ~1 Gt RSS-summa; LXC:ssä 13,9 Gt vapaata. **v1:n rinnakkaisuus = 1 ajo** (R4:n budjetti); 2 rinnakkaista on myöhempi optio, kun muisti ja levytila on mitattu. Kontille 1 Gt / 1 CPU (machine S). Tavoite: lämmin ajo (ei buildia, ei setupia) < 60 s sisältäen selaimen ja skenaariot.
