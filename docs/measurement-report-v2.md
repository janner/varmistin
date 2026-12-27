# Mittausraportti v2: generaattorin laatukierros ja 12 syötetyn bugin benchmark

Mitattu 24.12.2026 klo 06:39–07:02 UTC (08:39–09:02 EET). Kaikki luvut tulevat tiedostoista
`benchmark/v2/result.json`, `benchmark/v2/result.csv`, `benchmark/v2/scenarios.csv`,
`benchmark/v2/runs.json` ja `benchmark/v2/frozen/index.json`. Raakadata on
`benchmark/v2/.work/round{1,2}/home/runs/`, jota ei commitoida. Raportti ei pyöristä eikä pudota
ajoja. V1 (`benchmark/`, `docs/measurement-report.md`) on koskematon: sen luvut eivät muutu.

## Protokolla ja jäädytys

| Asia | Arvo |
|---|---|
| Kohdesovellus | `demo/shop` (synteettinen Astro-kauppa, ei backendia eikä asiakasdataa) |
| Bugit | samat 12 patchia kuin v1:ssä, yksi bugi / yksi tiedosto (`demo/shop/patches/`) + puhdas baseline |
| Malli | `deepseek/deepseek-v4.1-flash-1214`, temperature `0.2` |
| Promptiversio | `5`; `sha256:350075a1b400281f1fe220efc7755aac6116c903cbbd133807f19447f241f336` (järjestelmäprompti + output-skeema) |
| Jäädytys | commit `886e65c`, pohja `55bc7976`; `benchmark/v2/frozen/index.json` sisältää sha256:n jokaisesta skenaariosta |
| Jäädytetty | 23 skenaariota / 12 patchia, coverage-merkintä ennen ajoja |
| LLM-kutsuja per generointi | 2 (luonnos + tarkistuskierros), 24 kutsua / 12 patchia |
| Ajoalusta | `Linux-7.0.14-12-pve-x86_64-with-glibc2.41`, verkko `internal`; image digest K1 `sha256:6cb6f333c68867f5018342fa444400e8b782b8beca149740ff1fa14d96d70d84`, K2 `sha256:843e6cb017e82702b8ffb95a4182840b5ae7343603640601f64cb861dd1523f1` |
| Kierrokset | 2 × (puhdas + 12 bugia) = 26 ajoa, 92 skenaarioajoa, 200 kriteeriä; `r-20261224-063946-2edd` … `r-20261224-070227-409c` |

Kierrokset ajoivat eri imageilla (sama tag, eri digest), samasta syystä kuin v1:ssä:
`_install_scenarios` jättää ajon jälkeen repositorioon yhden untracked-tiedoston
(`.varmistin/scenarios/b12-checkout-failing-payment-blocks-order.yaml`), joka tulee kierros 2:n
build-kontekstiin. Kriteerierot kierrosten välillä ovat 0/100, joten digest ei ole mittari.

Jäädytysindeksin skenaariopoluissa oli ennen ensimmäistä ajoa kopioidun ajurin peruja väärä
hakemisto (`benchmark/frozen/…`); polut korjattiin ja jäädytyscommit ammendattiin ennen ajoja.
Skenaariotiedostot ja niiden sha256:t eivät muuttuneet. Skenaarioita ei muokattu käsin
jäädytyksen jälkeen (0 muokkausta).

## Generaattorin laatukierros (promptiversio 5)

V1:n juurisyy oli, että generaattori kirjoitti odotusarvot itse eikä lukenut niitä reposta.
Korjaukset ovat deterministisiä portteja, eivät uusi promptikehotus:

| Portti | Sääntö | Mihin se puree |
|---|---|---|
| faktat | sovelluksen README kokonaan (ennen 900 merkin leike), muutetun tiedoston HEAD-versio ja sen tuontimoduulit (`sources`) | hinnat, `SAVE20` = -$20.00, express $5.00 ja virheilmoitukset tulivat kontekstiin |
| E-value | rahasumma on repoluku, sen kaksinkertaistus tai kahden luvun summa/erotus; teksti kirjainkooltaan; alennus negatiivisena; luvut ja statukset repolukuina | v1:n keksityt $15.00 toimitusmaksu ja $115.00 summa, "$20.00" vs "-$20.00", "Canvas Tote" vs "Canvas tote" |
| reitti | selainskenaario avaa sivun, joka renderöi muutetun moduulin (`target_route`) | b09 jäi ostoskoriin eikä avannut `/order` |
| sivu | kriteerin `aria-label` on viimeksi avatulla sivulla | "[aria-label=Cart]" oli tuotesivulla, ei `/cart`-sivulla |
| kirjainkoko | jos diff poistaa `toUpperCase`/`toLowerCase`-normalisoinnin, kirjainkoon variantti on hyväksytty, ei hylätty | b03:n "save20 hylätään" olisi kaatanut puhtaan ajon |
| tarkistuskierros | toinen LLM-kutsu saa korjata arvon vain lainauksella, joka itse sisältää uuden arvon; korjaus ilman sellaista lainausta kirjataan mutta ei astu voimaan | v2:n katselmuksessa `const subtotal = …` oli "todiste" väärälle $85.00:lle |

Lähteet kirjataan skenaarioon: jokainen odotusarvo lisää `source.files`-kenttään ne repotiedostot,
joista arvo löytyi. Tarkistuskierroksen korjaukset, hylätyt lainaukset ja pudotetut
toistokriteerit ovat jäädytysindeksissä (`variants.<id>.corrections`, `unbacked`, `deduped`).

Lopullisessa vedossa tarkistuskierros ei korjannut yhtään arvoa eikä pudottanut yhtään
kriteeriä: deterministiset portit riittivät, ja tarkistuskierros jäi turvaverkoksi. Tämä on
raportoitu sellaisenaan, ei "tarkistuskierros korjasi N virhettä" -tuloksena.

Portit: 31 ehdotusta, 23 hyväksyttiin (74 %). Kahdeksan hylkäystä jakautuivat: 3 L6
(validointimuutoksen rajakriteeri puuttui), 3 L2 (toistuva kriteeri tai skenaarion itsensä
täyttämä arvo), 1 L3 (1 askel selainskenaariossa) ja 1 kirjainkoon rajaportti.

## Tulos suhteessa tavoitteisiin

| Mittari | Tavoite | Kierros 1 | Kierros 2 | Täyttyikö |
|---|---|---|---|---|
| Generoinnin kattavuus | 12/12 | 12/12 | 12/12 | **kyllä** |
| Havaitsemisaste (outcome `bugs`) | ≥ 10/12 | 12/12 | 12/12 | **kyllä** |
| False pass | 0/12 | 0/12 | 0/12 | **kyllä** |
| False bug (puhdas baseline `passed`) | 0 kriteeriä | 6/100 kriteeriä `bugs` | 6/100 | **ei** |
| Flaky-osuus skenaarioajoista | 0 | 0/46 | 0/46 | kyllä |
| Blocked-osuus | 0 | 0/13 ajoa, 0/46 skenaariota | sama | kyllä |
| Inconclusive-osuus | 0 | 0/100 kriteeriä | 0/100 | kyllä |
| Mediaaniaika / ajo | < 60 s | 40,2 s | 43,2 s | kyllä |
| Kustannus / ajo | < 0,05 EUR | 0,000169 EUR | sama | kyllä |

Molemmat kierrokset antoivat kriteeritasolla identtisen tuloksen (0/100 eroa), joten ajo on
deterministinen tässä ympäristössä eikä flaky-mittari voi erottaa mitään.

## Kattavuus 12/12 ja havaitseminen

Coverage-sääntö on sama kuin v1:ssä (`variants.toml`:n `route` per patch, koneellinen
`scenario_hits`, jäädytetty ennen ajoja). Jokaisella patchilla on vähintään yksi skenaario, joka
osoittaa muuttuneelle reitille. Reittiportti pakotti b09:n avaamaan `/order`-sivun, mikä oli v1:n
kattavuuspuute.

| Patch | Skenaarioita | Coverage | K1 | K2 | Aika K1/K2 (s) | Osuiko muutokseen |
|---|---|---|---|---|---|---|
| `b01-charge-100` | 3 | kyllä | bugs | bugs | 53,8 / 55,0 | kyllä (E2: veloitus 85 vs 100) |
| `b02-reload-loses-discount` | 3 | kyllä | bugs | bugs | 88,6 / 88,3 | kyllä (alennus katoaa) |
| `b03-coupon-case` | 1 | kyllä | bugs | bugs | 24,1 / 24,1 | kyllä (SAVE20 hylätään bugissa) |
| `b04-coupon-eligibility` | 2 | kyllä | bugs | bugs | 47,4 / 47,1 | kyllä (alennus väärälle tuotteelle) |
| `b05-cart-quantity` | 3 | kyllä | bugs | bugs | 66,0 / 66,8 | kyllä (määrä ei päivity) |
| `b06-orders-authorization` | 2 | kyllä | bugs | bugs | 91,5 / 91,5 | kyllä (E1: "1 order" vs "2 orders") |
| `b07-session-after-password-change` | 2 | kyllä | bugs | bugs | 40,2 / 43,2 | kyllä (istunto jää voimaan) |
| `b08-api-invalid-json` | 1 | kyllä | bugs | bugs | 7,0 / 7,6 | kyllä (200 vs 400) |
| `b09-confirmation-price` | 1 | kyllä | bugs | bugs | 24,1 / 24,2 | kyllä (`/order` $100 vs $80) |
| `b10-empty-name-validation` | 2 | kyllä | bugs | bugs | 37,1 / 37,3 | kyllä (tyhjä nimi menee läpi) |
| `b11-shipping-invoice` | 2 | kyllä | bugs | bugs | 26,7 / 27,3 | kyllä (lasku 80 vs 85) |
| `b12-payment-error-hidden` | 1 | kyllä | bugs | bugs | 24,3 / 24,3 | kyllä (virheviesti puuttuu) |

"Osuiko muutokseen" tarkoittaa, että patchia vastaava ajo tuotti `bugs` kriteeristä, joka meni
puhtaassa ajossa läpi. Tämä ehto täyttyy kaikilla 12 patchilla, joten havaitsemisaste 12/12 ei ole
kohinan kasvattama. Neljällä patchilla (b01, b04, b10, b11) osa niiden skenaarioista meni
bugiversiossa läpi, mutta jokaisella on vähintään yksi osuva kriteeri. b01:n tapauksessa läpi meni
`b01-checkout-charge-without-coupon`, joka läpäisee myös puhtaan ajon eikä siksi erota versioita.

## False bug: puhdas baseline ei mennyt läpi

Molemmilla kierroksilla puhdas ajo tuotti `bugs`: 46 skenaarioajosta 4 ja 100 kriteeristä 6
merkittiin bugeiksi. Epäonnistumiset ovat samat kummallakin kierroksella ja samat kuin ennen ajoja
tehdyssä skenaariokatselmuksessa ennakoitiin.

| Skenaario | Kriteeri | Havaittu | Odotettu | Syy |
|---|---|---|---|---|
| `b01-checkout-charge-with-express-shipping` | E1 | `$80.00` | `$85.00` | kriteeri osuu ostoskorin "Order total" -elementtiin, joka ei sisällä toimitusta; $85 on "Invoice total" |
| `b01-checkout-failing-payment-no-charge` | E2 | tyhjä | `$0.00` | maksun epäonnistuessa "Simulated charge" jää tyhjäksi, ei "$0.00" |
| `b06-orders-bob-sees-only-own-order` | E2, E3 | ei osumaa | rivin teksti | `role: listitem` + rivin teksti nimenä ei ole saavutettava nimi, joten locator ei löydä riviä |
| `b06-orders-list-only-signed-in-user` | E2, E3 | ei osumaa | rivin teksti | sama |

Kaikki kuusi ovat samaa luokkaa kuin v1:n locator- ja arvovirheet: odotusarvo on oikea luku mutta
väärä elementti tai väärä locator-muoto. Deterministiset portit eivät tätä luokkaa kokonaan
sulje: E-value-portti hyväksyy sekä $80.00:n että $85.00:n, koska molemmat ovat reposta johdettavia
(80.00 = 100.00 - 20.00, 85.00 = 80.00 + 5.00). Portti ei tiedä, kumpi elementti näyttää kumman
summan. b06:n tapauksessa vika on locator-muodossa, jota mikään portti ei tarkista.

Tästä syystä EARS-vaatimus "puhdas baseline `passed`" ei täyty, vaikka muut tavoitteet täyttyvät.
False pass 0/12 ja havaitsemisaste 12/12 ovat mitattuja, mutta puhdas ajo ei ole läpäisemätön:
sama bugimerkintä syntyy myös virheettömästä sovelluksesta, joten mittari ei ole vielä puhdas.

## Aika, kustannus ja generoinnin laatu

- Mediaaniaika kaikista ajoista 41,7 s (kierros 1: 40,2 s, kierros 2: 43,2 s). Puhdas ajo kestää
  156 s, koska se ajaa 23 skenaariota ja uusii epäonnistuneet kerran.
- Generointi: 0,004395 EUR, 150 495 input- ja 17 671 output-tokenia, 24 LLM-kutsua (2 per
  patch). Ajojen LLM-kutsut: 0 tokenia, 0 EUR (yksikään kriteeri ei ollut `visual`).
  Kustannus per ajo 0,000169 EUR (generointi jaettuna 26 ajolla).
- Generoinnin hyväksyntä: 23/31 ehdotettua skenaariota läpäisi portin (74 %); hylkäysten syyt
  ovat jäädytysindeksissä. Ihmisen osuus 0 %: skenaarioita ei muokattu käsin.

## Iterointiloki (4 generaattoriversiota)

Jokainen versio sai yhden generoinnin ja jäädytyksen; jäädytys katselmoitiin ennen ajoa, ja
puutteet veivät seuraavaan versioon. Vain lopullinen jäädytys (`886e65c`) on committoitu;
välijäädytykset korvattiin uudella generoinnilla eivätkä ne ole gitissä. Taulukon väliluvut ovat
generointiaikaisia, eikä niitä voi varmentaa repossa olevista artefakteista.

| Versio | Jäädytys | Katselmuksen löydös | Seuraava muutos |
|---|---|---|---|
| 2 | 17 skenaariota, coverage 12/12 | tarkistuskierros muutti oikean $80.00:n vääräksi ($85.00) lainauksella, joka ei sisältänyt arvoa; b03 odotti "save20 hylätään" (väärä suunta); b04 testasi tuntematonta koodia eligibility-haaran sijaan; b07 odotti välitilaa "Signed in" uloskirjautumisen jälkeen; b05 osui `[aria-label=Cart]`-elementtiin `/cart`-sivulla | lainauksen on sisällettävä arvo, sivuporras, välitilakiellot, L6-sanasto |
| 3 | coverage 10/12 (b04, b06 hylättiin) | sivuporras luki 900 merkin leikettä eikä nähnyt "Simulated charge" -labelia; L6 ei tuntenut sanoja "not eligible" ja "required" | koko sivu (1600 merkkiä), L6-sanasto, kirjainkoko ei ole validoinnin poisto |
| 4 | coverage 11/12 (b06) | b06:n kaksi skenaariota samalla id:llä ja toistuva kriteeri kaatoivat kumpaisenkin; b03 tuotti yhä väärän suunnan | toistuvan kriteerin pudotus, kirjainkoon rajaportti |
| 5 | 23 skenaariota, coverage 12/12 | ajo: puhdas baseline `bugs` (6 kriteeriä, ks. yllä) | versiokiintiö täynnä; tulos raportoidaan sellaisenaan |

## Johtopäätös

Tavoitteista täyttyvät kattavuus 12/12, havaitsemisaste 12/12, false pass 0/12, flaky 0, blocked
0, inconclusive 0, mediaaniaika 41,7 s ja kustannus 0,000169 EUR/ajo. Yksi tavoite ei täyty:
puhdas baseline ei ole `passed` (6 kriteeriä 100:sta, neljässä skenaariossa 46:sta).

Ero v1:een on mitattavissa: kattavuus nousi 11/12:sta 12/12:een, false pass laski 2/12:sta
0/12:een ja puhtaan ajon bugikriteerit laskivat 18/52:sta 6/100:aan. Jäljellä oleva virheluokka
on elementin ja arvon yhteensovitus (mikä elementti näyttää minkä summan) sekä locator-muoto,
joita E-value-portti ei voi ratkaista ilman sivun renderöidyn sisällön lukemista.

Design 15 §8:n mukaan lukuihin perustuvaa CV-väitettä ei kirjoiteta, koska baseline ei ole puhdas.
`docs/cv-bullets.md`:n tila on päivitetty näihin lukuihin, mutta ehdotetut rivit pysyvät ilman
numeroita.

## Mitä ei mitattu tai ei voida väittää

- Yksi malli, yksi promptiversio, yksi kone. Ei mallivertailua eikä toistoa eri laitteistolla.
- Yksikään generoitu kriteeri ei ollut visuaalinen, joten visio-judgen polku ei saanut osumaa.
- 12 bugia on pieni otos. Havaitsemisaste 12/12 tarkoittaa tätä skenaariojoukkoa, ei yleistä
  havaitsemiskykyä.
- Tarkistuskierros ei lopullisessa vedossa korjannut mitään, joten sen hyötyä ei ole mitattu
  positiivisella näytöllä; se on turvaverkko, jonka vaikutus näkyi versioiden 2 ja 3 katselmuksissa.
- Generaattorin determinismiä ei testattu: jokainen generointi on uusi LLM-veto.
- Julkinen repo ja push vaativat Jannen erillisen luvan. Tämä raportti ja `benchmark/v2/` on
  valmisteltu paikallisesti.

## Uusinta

```bash
~/.varmistin/venv/bin/python benchmark/v2/run.py generate   # uusi generointi -> uusi jäädytys
git add benchmark/v2 && git commit -m "benchmark v2: freeze scenarios"
~/.varmistin/venv/bin/python benchmark/v2/run.py run         # 2 kierrosta, tuore .work
~/.varmistin/venv/bin/python benchmark/v2/run.py report      # result.json + CSV + mittarit
```

Uusi mittaus on uusi versio (design 15 §6): tämän raportin luvut eivät muutu jälkikäteen, ja
seuraava generaattoriversio raportoidaan omilla luvuillaan.
