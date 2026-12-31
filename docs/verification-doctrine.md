# Verifioinnin yhdeksän sääntöä ja miten varmistin kattaa ne

Lähde: LifeOS `LIFEOS/RULES/Verification.md` (MIT, Daniel Miessler). Tämä dokumentti kertoo
jokaisen säännön yhdellä lauseella ja sen, mikä mekanismi tässä repossa toteuttaa sen. Sama
doktriini Hermeksen tyokulku-skillissä: `references/verification-doctrine.md`.

## 1. Sama polku kuin käyttäjällä

Väite sulkeutuu vain pyynnöllä, joka kulkee saman polun kuin käyttäjän selain; media tarkistetaan
tiedostosta itsestään.

Tässä repossa: `verify` ajaa journeyt oikealla Chromiumilla runner-kontissa
(`src/varmistin/driver.py`, Playwright), ja jokainen kriteeri saa evidenssin
(`screenshots/`, `video.webm`, `trace.zip`, `http/`, `logs/`). `curl` 200 tai DOM-luku ei ole
rinnakkainen todiste, eikä editorin näkymä todista videon rajausta tai synkkaa.

## 2. Verifioija ei käytettävissä ⇒ lykkää, älä korvaa

Ajamaton tarkistus ei ole koskaan läpi; heikompaa todistetta ei leimata "verified".

Tässä repossa: tulosenkoodi erottaa tilat toisistaan (`src/varmistin/outcome.py`: `passed`,
`bugs`, `blocked`, `blockers`, `unsupported`, `inconclusive`), ja exit-koodi kertoo saman
(0 passed, 3 blocked, 4 inconclusive, 5 ympäristö). `passed` vaatii evidenssitiedoston; jos
ympäristöä ei ole valmisteltu, `verify` ei aja vaan palauttaa exit 5 (`environment needs
preparation`) — se on lykkäys, ei läpäisy.

## 3. Ulkonäkö ≠ olemassaolo

DOM-luku todistaa elementin olevan koordinaateissa; ulkonäkö- ja kontrastiväite sulkeutuu vain
pikselikuvasta, jonka joku katsoi.

Tässä repossa: visiotuomari (`src/varmistin/judge.py`) ajetaan vain `visual`-kriteereille ja se
lukee viitatun kuvatiedoston itse; viittaus hylätään, jos tiedostoa ei kaapattu tässä ajossa tai
se on ajona alkuhetkeä vanhempi. Mekaaniset tarkistukset (`assertion`, `http`, `file`, `exit`)
menevät aina ennen visiota.

## 4. Toista ennen korjausta

Korjaus ilman toistettua vikaa on arvaus.

Tässä repossa: varmistin kirjoittaa jokaisesta `bugs`/`failed`-skenaariosta `fix-prompt.md`:n,
joka kantaa toistamisohjeet, odotetun ja havaitun, revision, run id:n ja evidenssipolut. Sama
paketti on `handoff`-kortin runko. Reproduktio on se tiedosto, ei kertomus siitä.

## 5. Ajallinen pitävyys

T+0 -probe ratsastaa lämpimällä cachella: DNS/TLS/CDN-väite sulkeutuu auktoriteetin omaan
listaukseen tai lykätään T+TTL:ään asti nimetyllä watcherilla.

Tässä repossa: repo ei tee DNS- eikä CDN-väitteitä, mutta sama periaate on revision ja
fingerprintin sitomisessa: ajo pätee sille revisionille, jonka se luki, ja ympäristön
fingerprintille — muuttunut recipe, lockfile tai pohjakuva ei aja vanhalla ympäristöllä (exit 5).
Evidenssin hashit (`manifest.json`, `evidence verify`) mahdollistavat saman aineiston
uudelleentarkistuksen myöhemmin, ja uusi head supersedaa vanhan ajon.

## 6. Palautuspariteetti korvattaessa tai poistettaessa

Ennen live-muutosta virtauksen baseline ja resurssin omistajuus auktoriteetista; jälkeen sama
listaus ja virtaus vähintään baseline-tasolla.

Tässä repossa: sama ajatus on puhtaan pohjan vaatimuksessa. `base_gate()`
(`src/varmistin/generator.py`) pudottaa kriteerin, joka ei mene läpi muuttumattomalla puulla —
jo valmiiksi rikki oleva kriteeri on väärä bugi, ei todiste diffistä. Ilman basetulosta kriteeri
ei mene läpi: todisteen puute ei ole läpäisy. `scripts/converge.sh` ajaa saman polun puhtaana
(`clean`) ja kahden bug-lapun kanssa (`charge`, `reload`), joten "korjaus" ei voi syntyä
rikkinäisestä lähtötasosta.

## 7. Cachen pitävyys — kolme paikkaa

Cache voi istua proben ja totuuden välissä response-, deploy- ja datapolulla; mocki ei toista
cachea.

Tässä repossa: ympäristön cache-avain on fingerprint, joten muuttumaton lockfile antaa
cache-osuman ja nolla setup-ajoa per run (design 13 §1); per-run data on aina tuore (uusi
tietokanta ja fixtures-seed), joten yhden ajon data ei vuoda seuraavaan. Testivaihe ajetaan
`--internal`-verkossa ilman ulospääsyä, joten verkon tila ei ole mikään oletus.

## 8. Kontrahtiprobe ennen rakentamista

Jokainen ulkoinen kontrahti saa yhden elävän proben, ja siihen nojaava kriteeri nimeää sen;
dokumentti ja muisti ovat oletus.

Tässä repossa: skenaariot validoidaan skeemaa vasten (`src/varmistin/schema/scenario.v1.json`,
`env.v1.json`) ja generoitu ehdotus kulkee lint-portin L1–L8 läpi ennen ajoa. `claims` lukee
reposta itsensä kertomat arvot (skenaariomäärä, outcome-enumin versio) sen sijaan että ne
kirjoitettaisiin dokumenttiin.

## 9. Portin pitävyys — portti on itse verifioimatonta koodia

Porttiin luotetaan vasta kun se on hylännyt tunnetun huonon ja päästänyt tunnetun hyvän, kun
ajettujen syötteiden määrä on laskettu, kun se nälkiintyy turvallisesti eikä epäonnistunut luku
koskaan ole arvo.

Tässä repossa: `make check` (ruff + pytest) on portti, `make claims` lukee repon omat väitteet,
`base_gate` hylkää/hyväksyy kriteerin basetuloksen mukaan ja `judge` hylkää evidenssin jota ei
kaapattu tässä ajossa. Eristyksen probet (`src/varmistin/selftest.py`) listaavat jokaisen
tarkistuksen erikseen — uid, docker-sock, kolme kirjoituskohdetta, viisi verkko-osoitetta ja
testivaiheen ulospääsy, yhteensä yksitoista — ja `leaks`-lista on tyhjä vain jos kaikki menivät
läpi. `verify --json` kirjoittaa jokaisen skenaarion tuloksen ja evidenssin, joten ajetut
kierrokset voi laskea tuloksesta eikä uskoa.

## Evidenssin kattavuus

Kun väite kvantifioi konttiin (sivusto, korpus, laivue, aineisto), kontin läpäisy ei todista
jäsenistä: probeaa jokainen käyttäjän näkemä tyyppi kerran renderöitynä tai ajettuna, ja anna
deterministisen portin pyyhkäistä loput. Verifioijalle annetaan askeleet ja evidenssivaatimus,
ei odotettua tulosta — muuten se perustelee itsensä siihen tulokseen.
