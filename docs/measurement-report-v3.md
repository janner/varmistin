# Mittausraportti v3: pohjavalidoinnin portti ja benchmark

Mitattu 24.12.2026 klo 13:22–13:41 UTC (15:22–15:41 EET). Kaikki luvut tulevat tiedostoista
`benchmark/v3/result.json`, `benchmark/v3/result.csv`, `benchmark/v3/scenarios.csv`,
`benchmark/v3/runs.json`, `benchmark/v3/frozen/index.json` ja `benchmark/v3/generate.json`.
Raakadata on `benchmark/v3/.work/round{1,2}/home/runs/`, jota ei commitoida. Raportti ei
pyöristä ajoja eikä pudota niitä. V1 (`benchmark/`, `docs/measurement-report.md`) ja v2
(`benchmark/v2/`, `docs/measurement-report-v2.md`) ovat koskemattomia: niiden luvut eivät muutu.

## Protokolla ja jäädytys

| Asia | Arvo |
|---|---|
| Kohdesovellus | `demo/shop` (synteettinen Astro-kauppa, ei backendia eikä asiakasdataa) |
| Bugit | samat 12 patchia kuin v1:ssä ja v2:ssa, yksi bugi / yksi tiedosto (`demo/shop/patches/`) + puhdas baseline |
| Malli | `deepseek/deepseek-v4.1-flash-1214`, temperature `0.2` |
| Promptiversio | `6`; `sha256:12be0a3d21cd00a5bb57022baf4162c377e38ad35b9abe4de300b8c44548b982` (järjestelmäprompti + output-skeema) |
| Generointi | 13:15:56–13:20:18 UTC, 12 varianttia, 2 LLM-kutsua per patch (24 kutsua) |
| Jäädytys | commit `3bdf036` klo 13:22:10 UTC; `benchmark/v3/frozen/index.json` sisältää sha256:n jokaisesta skenaariosta |
| Jäädytetty | 21 skenaariota / 12 patchia, coverage-merkintä ennen ajoja |
| Ajojen revisio | `c57cd7f` (jäädytyscommitin jälkeen tuli yksi testimuutos; jäädytetyt tiedostot ennallaan, `run` vartioi hashit) |
| Ajoalusta | `Linux-7.0.14-12-pve-x86_64-with-glibc2.41`, verkko `internal`, image digest `sha256:70730a9c92fa813833525c25d08a1889aa51936d8e7be57496cb098abfc9b757` molemmilla kierroksilla |
| Kierrokset | 2 × (puhdas + 12 bugia) = 26 ajoa, 84 skenaarioajoa, 168 kriteeriä; `r-20261224-132238-dbab` … `r-20261224-134012-3445` |

Toisin kuin v1:ssä ja v2:ssa, kierrokset ajoivat **samalla image-digestillä**. Syy on tässä
vaiheessa korjattu `_restore_repo`: ajon jälkeen repositorioon jäänyt untracked-skenaariotiedosto
poistetaan ennen seuraavaa ajoa, joten se ei enää päädy kierros 2:n build-kontekstiin.

## Pohjavalidoinnin portti

Ennen jäädytystä jokaisen patchin kriteerit ajettiin **muuttumattomalla pohjapuulla** (patch
revertattuna, HEAD) samassa Docker-sandboxissa samalla `varmistin verify`-komennolla kuin
mittausajot. Portti on deterministinen ja sama kaikille patcheille: se ei katso patchia
päättäessään, eikä se koskaan korjaa odotusarvoa. Kriteeri, joka ei läpäise puhdasta pohjaa,
**pudotetaan**; skenaario jäädytetään niillä kriteereillä, jotka läpäisivät. Kriteeri, jolle ei
tullut pohjatulosta, tulkitaan samoin: ei todistetta läpäisystä ei ole läpäisy.

V3:n dry run osoitti, miksi pudotus on koko sääntö eikä korjaus. Ensimmäinen luonnos syötti
pohjan epäonnistumiset generaattorin tarkistuskierrokselle korjattaviksi. Yhdellä patchilla
(b01) tarkistuskierros kirjoitti ostoskorin `$85.00`-odotuksen muotoon `$80.00` molempiin
kriteereihin — arvo, jonka bugi itse tuottaa. Portti olisi hyväksynyt skenaarion, joka läpäisee
myös bugin: havaitseminen olisi kadonnut ilman että mikään luku olisi sitä näyttänyt. Tästä
syystä lopullinen portti vain pudottaa. Dry run ajettiin b01:lle (`--only b01-charge-100`)
kahdesti, luonnoksella 13:13:11 UTC ja lopullisella säännöllä 13:15:13 UTC; kumpaakaan ei
jäädytetty. Promptiversio pysyi samana (v6).

Kierroksen portti: 45 kriteeriä tarkistettiin pohjalla, 3 pudotettiin kolmessa skenaariossa.

| Skenaario | Kriteeri | Odotettu | Havaittu pohjalla | Syy |
|---|---|---|---|---|
| `b01-checkout-charge-with-express-shipping` | E1 `Order total` | `$85.00` | `$80.00` | ostoskorin "Order total" ei sisällä toimitusta; $85 on "Invoice total" (sama luokka kuin v2:n false bug) |
| `b01-checkout-failing-payment-no-charge` | E2 `Simulated charge` | `$0.00` | tyhjä | maksun epäonnistuessa kenttä jää tyhjäksi, ei `$0.00` |
| `b06-orders-list-only-signed-in-user` | E2 `role: listitem` + rivin teksti | `O-1001 Alice Example $80.00` | ei osumaa | rivin teksti ei ole saavutettava nimi, joten locator ei löydä riviä |

Pudotetut kriteerit ovat ne v2:n false-bug-kriteerit, jotka generoituivat uudelleen (b01 E1, b01
E2, b06 E2). V2:n kuudesta false-bug-kriteeristä kolme muuta eivät enää toistuneet: b06:n
bob-skenaariota ei generoitunut uudelleen ja list E3 putosi dedupessa. Kriteeri-id:t jäävät
ennalleen, joten pudotus näkyy niistä (express-skenaariossa on E2 ja E3 ilman E1-kriteeriä), ja
jokainen tarkistettu kriteeri tuloksineen on `frozen/index.json`issa
(`variants.<id>.base_gate`).

Portin hinta: 12 ylimääräistä verify-ajoa (1–3 skenaariota kukin) ennen jäädytystä, 0 LLM-tokenia.
Koko generointi kesti 4 min 22 s sisältäen sekä LLM-kutsut että pohja-ajot. Pohja-ajot eivät ole
mittausajoja eivätkä ne sisälly alla oleviin aikalukuihin.

## Tulos suhteessa tavoitteisiin

| Mittari | Tavoite | Kierros 1 | Kierros 2 | Täyttyikö |
|---|---|---|---|---|
| Generoinnin kattavuus | 12/12 | 12/12 | 12/12 | **kyllä** |
| Havaitsemisaste (outcome `bugs`) | ≥ 10/12 | 12/12 | 12/12 | **kyllä** |
| False pass | 0/12 | 0/12 | 0/12 | **kyllä** |
| False bug (puhdas baseline `passed`) | 0 kriteeriä | `passed`, 0/42 kriteeriä | `passed`, 0/42 | **kyllä** |
| Flaky-osuus skenaarioajoista | 0 | 0/42 | 0/42 | kyllä |
| Blocked-osuus | 0 | 0/13 ajoa, 0/42 skenaariota | sama | kyllä |
| Inconclusive-osuus | 0 | 0/84 kriteeriä | 0/84 | kyllä |
| Mediaaniaika / ajo | < 60 s | 41,6 s | 41,9 s | kyllä |
| Kustannus / ajo | < 0,05 EUR | 0,000147 EUR | sama | kyllä |

Molemmat kierrokset antoivat kriteeritasolla identtisen tuloksen (0/84 eroa), joten ajo on
deterministinen tässä ympäristössä eikä flaky-mittari voi erottaa mitään.

## Kattavuus 12/12 ja havaitseminen

Coverage-sääntö on sama kuin v1:ssä ja v2:ssa (`variants.toml`:n `route` per patch, koneellinen
`scenario_hits`, jäädytetty ennen ajoja). Jokaisella patchilla on vähintään yksi skenaario, joka
osoittaa muuttuneelle reitille.

| Patch | Skenaarioita | Coverage | K1 | K2 | Aika K1/K2 (s) | Osuvat kriteerit (odotus → havaittu bugissa) |
|---|---|---|---|---|---|---|
| `b01-charge-100` | 3 | kyllä | bugs | bugs | 43,9 / 44,0 | 2: kahden toten `Simulated charge` $180.00 → $200.00; express `Simulated charge` $85.00 → $100.00 |
| `b02-reload-loses-discount` | 2 | kyllä | bugs | bugs | 52,1 / 51,8 | 3: `Invoice total` $85.00 → $105.00; `Discount` -$20.00 → $0.00; `Order total` $80.00 → $100.00 |
| `b03-coupon-case` | 1 | kyllä | bugs | bugs | 23,6 / 24,0 | 1: `Coupon error` "Coupon not eligible for these items" → "Invalid coupon" |
| `b04-coupon-eligibility` | 2 | kyllä | bugs | bugs | 81,6 / 82,6 | 6: `Coupon error` tyhjä, `Discount` $0.00 → -$20.00, `Order total` $50.00/$25.00 → $30.00/$5.00 |
| `b05-cart-quantity` | 2 | kyllä | bugs | bugs | 60,0 / 60,5 | 4: `Subtotal` ja `Order total` $200.00/$50.00 → $100.00/$25.00 |
| `b06-orders-authorization` | 1 | kyllä | bugs | bugs | 23,9 / 23,8 | 1: `Orders shown` "1 order" → "2 orders" |
| `b07-session-after-password-change` | 2 | kyllä | bugs | bugs | 41,6 / 41,9 | 2: `Session` "Signed out" → "Signed in" |
| `b08-api-invalid-json` | 1 | kyllä | bugs | bugs | 7,7 / 7,8 | 2: status 400 → 200; `error` "invalid order payload" → tyhjä runko |
| `b09-confirmation-price` | 2 | kyllä | bugs | bugs | 26,7 / 27,1 | 1: `/order` `Order total` $80.00 → $100.00 |
| `b10-empty-name-validation` | 2 | kyllä | bugs | bugs | 37,0 / 37,6 | 2: `Form error` "Name is required" → tyhjä; `Order confirmed` tyhjä → "Order confirmed" |
| `b11-shipping-invoice` | 2 | kyllä | bugs | bugs | 40,6 / 40,8 | 2: `Invoice total` $85.00 → $80.00; $105.00 → $100.00 |
| `b12-payment-error-hidden` | 1 | kyllä | bugs | bugs | 45,2 / 45,1 | 3: `Payment error` "Payment failed" → tyhjä; `Order confirmed` tyhjä → "Order confirmed"; `Simulated charge` tyhjä → $80.00 |

"Osuvat kriteerit" tarkoittaa kriteerejä, jotka menivät puhtaassa ajossa läpi ja bugiajossa
`bugs` — eli kriteeri, joka erottaa versiot. Niitä on 29 kappaletta 42:sta, ja jokaisella
patchilla vähintään yksi. Havaitsemisaste 12/12 ei siis ole kohinan kasvattama.

## Generoinnin laatu

Portit: 28 ehdotusta, 21 hyväksyttiin (75 %). Seitsemän hylkäystä: 2 L6 (validointimuutoksen
rajakriteeri puuttui), 2 L2 (skenaario assertoi itse täyttämänsä arvon), 2 reitti (b09:n
skenaariot eivät avanneet `/order`-sivua) ja 1 kirjainkoon rajaportti (b03: `save20` hyväksytään,
ei hylätä). Tarkistuskierros ei korjannut yhtään arvoa (`corrections` 0, `unbacked` 0) ja pudotti
yhden toistuvan kriteerin (`deduped` 1). Ihmisen osuus 0 %: jäädytetyt skenaariot ovat
generaattorin kirjoittamia sellaisinaan, eikä niitä muokattu jäädytyksen jälkeen (`run` vartioi
hashit). Generaattoriversioita tällä kierroksella on yksi, promptiversio 6; portin dry run tehtiin
samalla versiolla eikä jäädyttänyt mitään, joten versiokiintiötä (3) ei käytetty.

Promptiversion 6 ainoa sisältömuutos on järjestelmäpromptin sääntö: odotuksen on pidettävä myös
sovelluksessa ennen muutosta, ja kriteeri, joka jo epäonnistuu muuttumattomassa sovelluksessa, on
false bug. Tarkistuskierroksen teksti on ennallaan.

## Aika ja kustannus

- Mediaaniaika kaikista ajoista 41,75 s (kierros 1: 41,6 s, kierros 2: 41,9 s). Puhdas ajo kestää
  63,0 / 64,3 s, koska se ajaa 21 skenaariota ja uusii epäonnistuneet kerran. Kierrosten
  yhteenlaskettu ajoaika 1 098,2 s.
- Generointi: 0,003815 EUR, 142 823 input- ja 12 907 output-tokenia, 24 LLM-kutsua. Ajojen
  LLM-kutsut: 0 tokenia, 0 EUR. Kustannus per ajo 0,000147 EUR (generointi jaettuna 26 ajolla).
- Todisteet: 80 browser-skenaarioajoa (40 per kierros) tuottivat videon ja trace.zipin;
  4 HTTP-skenaarioajoa (b08) eivät tuota videota. Kriteerikuvia 160.

## Vertailu v1:een ja v2:een

| Mittari | v1 | v2 | v3 |
|---|---|---|---|
| Kattavuus | 11/12 | 12/12 | 12/12 |
| Havaitsemisaste | 10/12 (raaka) | 12/12 | 12/12 |
| False pass | 2/12 | 0/12 | 0/12 |
| Puhdas baseline | `bugs`, 18/52 kriteeriä | `bugs`, 6/100 kriteeriä | `passed`, 0/84 kriteeriä |
| Mediaani / ajo | 36 s | 41,7 s | 41,8 s |
| Kustannus / ajo | 0,000067 EUR | 0,000169 EUR | 0,000147 EUR |

V2:n jäljellä ollut virheluokka — oikea luku väärässä elementissä ja locator, joka ei osu riviin —
poistui pudottamalla ne kriteerit, jotka eivät läpäisseet puhdasta pohjaa. Havaitseminen ei
heikentynyt, koska jokaisella patchilla oli muita kriteerejä, jotka läpäisevät pohjan ja kaatuvat
bugissa.

## Mitä ei mitattu tai ei voida väittää

- Yksi malli, yksi promptiversio, yksi kone. Ei mallivertailua eikä toistoa eri laitteistolla.
- Yksikään generoitu kriteeri ei ollut visuaalinen, joten visio-judgen polku ei saanut osumaa.
- 12 bugia on pieni otos. Havaitsemisaste 12/12 tarkoittaa tätä skenaariojoukkoa, ei yleistä
  havaitsemiskykyä.
- Portti mittaa vain, läpäiseekö kriteeri pohjan; se ei takaa, että kriteeri kaatuu bugissa.
  Havaitseminen mitataan erikseen ajoissa, ja tässä se oli 12/12. Portti ei myöskään korjaa
  kriteeriä, jonka locator on väärä mutta joka sattuu löytämään jonkin elementin.
- Generaattorin determinismiä ei testattu: jokainen generointi on uusi LLM-veto. V3:n dry run
  (yksi patch, ei jäädytetty) tuotti eri skenaariot kuin varsinainen generointi.
- Portin 12 pohja-ajoa kestivät yhteensä 155 s (n. 2,5 min) eivätkä kuluttaneet LLM-tokenia; ne
  eivät sisälly mediaaniin eivätkä kustannuslukuun.
- Julkinen repo ja push vaativat Jannen erillisen luvan. Tämä raportti ja `benchmark/v3/` on
  valmisteltu paikallisesti.

## Uusinta

```bash
~/.varmistin/venv/bin/python -m varmistin env build --repo .   # pohjaportti ajaa verifyn
~/.varmistin/venv/bin/python benchmark/v3/run.py generate      # generointi + pohjaportti, jäädytys
git add benchmark/v3 && git commit -m "benchmark v3: freeze scenarios"
~/.varmistin/venv/bin/python benchmark/v3/run.py run           # 2 kierrosta, 26 ajoa
~/.varmistin/venv/bin/python benchmark/v3/run.py report        # result.json + CSV + mittarit
```

Uusi mittaus on uusi versio (design 15 §6): tämän raportin luvut eivät muutu jälkikäteen.
