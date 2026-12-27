# Mittausraportti: 12 syötetyn bugin benchmark (vaihe 5)

Mitattu 23.12.2026 klo 22:13–22:38 UTC (24.12. klo 00:13–00:38 EET). Kaikki luvut tulevat
tiedostoista `benchmark/result.json`, `benchmark/result.csv`, `benchmark/scenarios.csv` ja
`benchmark/frozen/index.json`; raaka-aineisto on `benchmark/.work/round{1,2}/home/runs/` ja
`benchmark/runs.json`. Tämä raportti ei pyöristä eikä pudota ajoja. `.work/`-hakemistoa ei
commitoida (se on ajonaikainen työtila), joten jaetut raakatiedostot ovat `runs.json` ja
`result.json`.

## Protokolla ja jäädytys

| Asia | Arvo |
|---|---|
| Kohdesovellus | `demo/shop` (synteettinen Astro-kauppa, ei backendia eikä asiakasdataa) |
| Bugit | 12 patchia, yksi bugi / yksi tiedosto (`demo/shop/patches/`) + puhdas baseline |
| Malli | `deepseek/deepseek-v4.1-flash-1214`, temperature `0.2` |
| Promptiversio | `sha256:77512cdb5f2090750d88cdfed5c150d7c110916e6408f78db81f79e82899acaf` (järjestelmäprompti + output-skeema) |
| Jäädytys | commit `68f9eb1`, pohja `1dfbd9b5ac5f`; `benchmark/frozen/index.json` sisältää sha256:n jokaisesta skenaariosta |
| Jäädytetty | 24 skenaariota / 12 patchia, coverage-merkintä ennen ajoja |
| Ajoalusta | `Linux-7.0.14-12-pve-x86_64-with-glibc2.41`, image digest K1 `sha256:2847a0d37c9ee8ae3ab3480e08eecd7e6b3144a394f3d764c20497c14455bf98`, K2 `sha256:70dfcf4d49feaaeaacd8cbfef1e896d8f5047bfb48b391f4b3034a6a5ac84cc6`, verkko `internal` |
| Kierrokset | 2 × (puhdas + 12 bugia) = 26 ajoa, 96 skenaarioajoa; `r-20261223-221317-80ef` … `r-20261223-223818-2f07` |

Kierrokset ajoivat eri imageilla (sama tag, eri digest). Syy: kierros 2:n build-kontekstiin tuli
kierros 1:n jälkeen kaksi untracked-tiedostoa, `.varmistin/scenarios/b12-…yaml`
(`_install_scenarios`in jäänne) ja keskeneräinen `docs/cv-bullets.md`, joten image rakentui
uudelleen. Digest voi siis vaihtua kierrosten välillä eikä se ole osa mittaria; lukuihin tällä ei
ole vaikutusta (kriteerierot 0/48).

Generointi ajettiin tuotantoputkella (`repo_analysis.analyze` → `generator.generate`, sama lint-portti
L1-L8) jokaiselle patchille erikseen patchin ollessa sovellettuna. Skenaariot ja
coverage-merkinnät jäädytettiin committiin `68f9eb1` ennen ensimmäistäkään ajoa; `benchmark/run.py run`
vertaa jokaisen skenaarion sha256:n jäädytysindeksiin ja kieltäytyy ajamasta, jos teksti on muuttunut.

EARS 1:n mukaiset kentät ovat koneellisesti luettavissa: `result.csv` sisältää rivin per ajo
(`round, variant, kind, outcome, process_exit, seconds, run_id, scenarios, generated_scenarios,
coverage, cost_eur, input_tokens, output_tokens, blocked`) ja `scenarios.csv` rivin per
skenaarioajo (`criteria_passed`, `criteria_bugs`, `criteria_other`, `flaky`). `result.json`
kantaa lisäksi jokaisen kriteerin, revision, image digestin ja timings-erittelyn.

Kierroskohtaiset `revision.dirty` -liput ovat `true`, koska ajon aikana työpuuhun asennetaan
skenaariokirjasto ja sovelletaan patch. Patchista tallentuu `patch_sha256` jokaiseen ajoon, joten
ajon voi silti jäljittää täsmälleen siihen tekstiin, joka oli sovellettuna.

## Tulos suhteessa tavoitteisiin

Tavoitteet: design 15 §4. Kustannus on generointi + ajon LLM-kutsut jaettuna ajomäärällä; tässä
ajossa visio-judgea ei kutsuttu kertaakaan (`run_input` = 0), joten ajon osuus on 0 EUR.

| Mittari | Tavoite | Kierros 1 | Kierros 2 | Täyttyikö |
|---|---|---|---|---|
| Generoinnin kattavuus | 12/12 | 11/12 | 11/12 | **ei** (b09) |
| Havaitsemisaste (outcome `bugs`) | ≥ 10/12 | 10/12 (10/11 katetuista) | 10/12 (10/11 katetuista) | luku täyttyy, mutta ei ole tulkittavissa (ks. false bug) |
| False pass | 0/12 | 2/12 | 2/12 | **ei** |
| False bug (puhdas baseline `passed`) | 0/1 per kierros | 1/1 (`bugs`) | 1/1 (`bugs`) | **ei** |
| Flaky-osuus skenaarioajoista | 0 | 0/48 | 0/48 | kyllä |
| Blocked-osuus | 0 | 0/13 ajoa, 0/48 skenaariota | sama | kyllä |
| Inconclusive-osuus | 0 | 0/48 skenaariota | 0/48 | kyllä |
| Mediaaniaika / ajo | < 60 s | 36,2 s | 36,3 s | kyllä |
| Kustannus / ajo | < 0,05 EUR | 0,000067 EUR | sama | kyllä |

Havaitsemisaste, false pass ja false bug ovat molemmilla kierroksilla täsmälleen samat, samoin
kaikki 18 epäonnistunutta kriteeriä puhtaassa ajossa. Ajo on siis deterministinen tässä
ympäristössä: flaky-mittari ei voi erottaa mitään, koska mitään ei vaihdellut.

## Kattavuus: 11/12

Kattavuussääntö on kirjattu ennen generointia (`variants.toml`: `route` per patch) ja sitä sovelsi
`benchmark/run.py` ennen ajoja (`scenario_hits`: askel tai tarkistus osoittaa muuttuneelle reitille).
Yksi patch jäi ilman reitille osuvaa skenaariota:

- `b09-confirmation-price` (reitti `/order`). Generaattori tuotti kaksi skenaariota, jotka käyvät
  `/cart`-sivulla ja klikkaavat "Complete checkout", mutta kumpikaan ei navigoi `/order`-sivulle.
  Ne tarkistavat `Order total` -elementin siltä sivulta, jolle ne jäivät, eli ostoskorista. Siksi
  coverage = ei ja sama skenaario myös läpäisee bugiversion (ks. alla).

## Havaitseminen ja false pass patchikohtaisesti

K1 = kierros 1, K2 = kierros 2. Outcome on koko ajon tulos: `bugs` jos yksikin kriteeri on `bugs`.

| Patch | Reitti | Skenaarioita | Coverage | K1 | K2 | Aika K1/K2 (s) |
|---|---|---|---|---|---|---|
| `b01-charge-100` | `/cart` | 3 | kyllä | bugs | bugs | 26,9 / 27,6 |
| `b02-reload-loses-discount` | `/cart` | 3 | kyllä | bugs | bugs | 50,6 / 50,7 |
| `b03-coupon-case` | `/cart` | 1 | kyllä | passed | passed | 7,6 / 7,5 |
| `b04-coupon-eligibility` | `/cart` | 2 | kyllä | bugs | bugs | 44,9 / 44,9 |
| `b05-cart-quantity` | `/cart` | 3 | kyllä | bugs | bugs | 88,6 / 88,7 |
| `b06-orders-authorization` | `/orders` | 2 | kyllä | bugs | bugs | 80,7 / 79,7 |
| `b07-session-after-password-change` | `/account` | 1 | kyllä | bugs | bugs | 36,2 / 36,3 |
| `b08-api-invalid-json` | `/api/order.json` | 2 | kyllä | bugs | bugs | 5,2 / 5,3 |
| `b09-confirmation-price` | `/order` | 2 | **ei** | passed | passed | 11,1 / 11,5 |
| `b10-empty-name-validation` | `/cart` | 1 | kyllä | bugs | bugs | 32,5 / 31,3 |
| `b11-shipping-invoice` | `/cart` | 3 | kyllä | bugs | bugs | 49,9 / 50,3 |
| `b12-payment-error-hidden` | `/cart` | 1 | kyllä | bugs | bugs | 21,7 / 21,9 |

Kaksi bugia läpäisi molemmilla kierroksilla (false pass 2/12):

- `b03-coupon-case`: bugi hyväksyy kuponin väärällä kirjainkoolla (`save20`). Generoitu skenaario
  testaa tuntematonta koodia (`NOTACOUPON`), jonka bugiversiokin hylkää. Skenaario ei siis osu
  muuttuneeseen haaraan. Generaattori ehdotti kolmea skenaariota, joista lint-portti hylkäsi kaksi.
- `b09-confirmation-price`: kumpikin skenaario tarkistaa ostoskorin `Order total` -elementin, joka
  on oikein myös bugiversiossa. Bugi näkyy vain `/order`-sivulla, jota skenaario ei avaa.

## False bug: puhdas baseline ei mennyt läpi

Molemmilla kierroksilla puhdas ajo tuotti `bugs`: 24 skenaariosta 13 `bugs` ja 11 `passed`,
yhteensä 52 kriteeristä 18 `bugs` ja 34 `passed`. Epäonnistumiset ovat samat kummallakin
kierroksella. Luokittelu on tehty virhetekstistä, se ei ole jäädytetty kenttä.

| Skenaario | Kriteeri | Virhe | Havaittu | Luokka | Selitys |
|---|---|---|---|---|---|
| `b01-checkout-charge-with-express-shipping` | E2 | Locator expected to have text '$80.00' | $85.00 | raha | toimitusmaksu jää pois odotuksesta ($80 vs. $85) |
| `b02-cart-coupon-persists-after-reload` | E1 | Locator expected to have text '$20.00' | -$20.00 | raha | alennuksen etumerkki ($20 vs. -$20) |
| `b02-product-add-to-cart-updates-cart-count` | E1 | Locator expected to contain text 'Canvas Tote' | 1 × Canvas tote | teksti | kirjainkoko ("Canvas Tote" vs. "Canvas tote") |
| `b04-coupon-rejected-for-ineligible-items` | E1 | Locator expected to have text 'Coupon not eligible for these items' | — | teksti | virheilmoitusta ei löydy, elementti tyhjä |
| `b04-coupon-rejected-for-ineligible-items` | E2 | Locator expected to have text '$0.00' | -$20.00 | raha | alennuksen etumerkki ($0.00 vs. -$20.00) |
| `b04-coupon-rejected-for-ineligible-items` | E3 | Locator expected to have text '$100.00' | $80.00 | raha | alennus jää pois odotuksesta ($100 vs. $80) |
| `b05-add-same-product-twice-increments-quantity` | E1 | Locator expected to contain text '2' | — | locator | osumaa ei ole, odotus "2", havaittu null |
| `b05-add-same-product-twice-persists-after-reload` | E2 | Locator expected to contain text '2' | — | locator | osumaa ei ole, odotus "2" |
| `b06-orders-list-for-second-account-is-isolated` | E2 | Locator expected to contain text 'O-1002' | 1 order | locator | osuu yhteenvetoon "1 order", ei tilausrivin tunnukseen |
| `b06-orders-list-for-second-account-is-isolated` | E3 | Locator expected to have text 'O-1001' | 1 order | locator | osuu yhteenvetoon "1 order", ei hintaan |
| `b06-orders-list-only-signed-in-users-orders` | E2 | Locator expected to contain text 'O-1001' | 1 order | locator | osuu yhteenvetoon "1 order" |
| `b06-orders-list-only-signed-in-users-orders` | E3 | Locator expected to contain text '$80.00' | 1 order | locator | osuu yhteenvetoon "1 order" |
| `b07-password-change-ends-session` | E2 | Locator expected to have text 'Sign in' | — | locator | osumaa ei ole, odotus "Sign in" |
| `b10-checkout-blank-name-rejected` | E2 | Locator expected to have text '$0.00' | — | raha | odotus $0.00, elementti tyhjä (väärä elementti) |
| `b11-invoice-total-includes-express-shipping` | E1 | Locator expected to have text '$15.00' | $5.00 | raha | keksitty toimitusmaksu $15.00, todellinen $5.00 |
| `b11-invoice-total-includes-express-shipping` | E2 | Locator expected to have text '$115.00' | $105.00 | raha | sama virhe summassa ($115 vs. $105) |
| `b11-invoice-total-with-discount-and-shipping` | E2 | Locator expected to have text '$95.00' | $85.00 | raha | sama virhe summassa ($95 vs. $85) |
| `b12-checkout-failing-payment-is-rejected` | E2 | Locator expected to have text '$80.00' | — | locator | odotus $80.00, elementti tyhjä (väärä elementti) |

Luokat: 8 raha-aritmetiikkaa tai etumerkkiä, 8 locatoria jotka eivät osu oikeaan elementtiin,
2 tekstiä (kirjainkoko, puuttuva virheilmoitus). Yhteinen juurisyy on, että generaattori kirjoitti
odotetun arvon väärin, vaikka kaupan README ja lähdekoodi kertovat arvot ($100 tote, SAVE20 = $20
alennus, express $5): se ei laskenut toimitusmaksua, vaihtoi alennuksen etumerkin ja osoitti
locatorin sivun yleisnimeen, joka on olemassa myös toisella sivulla.

Tämän seurauksena raaka havaitsemisaste 10/12 ei ole todiste oikeasta havaitsemisesta:
sama odotusarvovirhe merkitsee virheellisen sovelluksen bugiksi, joten osa "havaituista" bugeista
voi olla samaa kohinaa. Siksi tavoitteita ei voi katsoa saavutetuiksi, vaikka 10/12 ylittää
numeerisen riman.

## Aika, kustannus ja generoinnin laatu

- Mediaaniaika kaikista ajoista 36,2 s (kierros 1 36,2 s,
  kierros 2 36,3 s). Puhdas ajo kestää 303 s, koska se ajaa
  kaikkien patchien skenaariot (24 kpl) ja uusii epäonnistuneet kerran. Yhden ajon sisäinen erittely
  (esimerkkiajo): valmistelu 3,1 s, testaus 22,1 s, aggregointi 0,02 s.
- Generointi: 0,001741 EUR, 43 247 input- ja
  10 275 output-tokenia. Ajojen LLM-kutsut: 0 tokenia, 0 EUR
  (yksikään generoitu kriteeri ei ollut `visual`, joten visio-judgea ei kutsuttu).
  Kustannus per ajo 0,000067 EUR.
- Generoinnin hyväksyntä: 24/26 ehdotettua skenaariota läpäisi lint-portin
  (92,3 %). Yhtään skenaariota ei muokattu käsin jäädytyksen jälkeen
  (0 muokkausta), eli ihmisen osuus on 0 %.

## Johtopäätös

Tavoitteista täyttyvät mediaaniaika, kustannus, flaky- ja blocked-osuus. Kolme tavoitetta ei
täyty: kattavuus (11/12), false pass (2/12) ja puhdas baseline (`bugs` molemmilla kierroksilla).
EARS-kohdan 2 mukaisesti raportti sanoo tämän, eikä lukuihin perustuvaa CV-väitettä kirjoiteta:
`docs/cv-bullets.md`:ään ehdotetut rivit eivät sisällä lukuja. Luvut ovat saman tiedoston
tila-/raportointiosassa ja `docs/blog-draft.md`:ssa raakoina, raot kirjaten (design 15 §8 sallii
luvut katsellun raportin jälkeen).

Sen sijaan mitattuna voi sanoa: protokolla toistui identtisesti kahdesti (0 flaky, 0 blocked,
0 inconclusive), jokaisella tuomiolla on evidence levyllä, mediaaniaika 36,2 s
ja kustannus 67 µEUR per ajo. Nämä ovat järjestelmän ominaisuuksia,
eivät väite generaattorin laadusta.

## Mitä ei mitattu tai ei voida väittää

- Yksi malli, yksi promptiversio, yksi kone, yksi Docker-image. Ei mallivertailua eikä toistoa eri
  laitteistolla.
- Yksikään generoitu kriteeri ei ollut visuaalinen, joten visio-judgen polku ei saanut tässä
  ajossa yhtään osumaa. Se on testattu yksikkötasolla, ei benchmarkissa.
- 12 bugia on pieni otos; yhden patchin kattavuuspuute laskee havaitsemisen katon 11/12:een, joten
  tavoite 12/12 ei ollut tällä skenaariojoukolla edes mahdollinen.
- Benchmark ei kerro, toimiiko generaattori oikeissa repoversionissa; ne ovat vaiheen 4 pilottien
  aihe eivätkä osa tätä mittausta.
- Julkinen repo ja push vaativat Jannen erillisen luvan (design 15 §7). Tämä raportti ja `benchmark/`
  on valmisteltu paikallisesti; `docs/release-checklist.md` listaa, mitä julkaistaisiin.

## Uusinta

```bash
~/.varmistin/venv/bin/python benchmark/run.py generate   # uusi generaattoriversio -> uusi jäädytys
git add benchmark && git commit -m "benchmark: freeze scenarios"
~/.varmistin/venv/bin/python benchmark/run.py run         # 2 kierrosta, tuore VARMISTIN_HOME
~/.varmistin/venv/bin/python benchmark/run.py report      # result.json + CSV + mittarit
```

Uusi mittaus on uusi versio (design 15 §6): tämän raportin luvut eivät muutu jälkikäteen, ja
mahdollinen korjattu generaattori raportoidaan erikseen omilla luvuillaan.
