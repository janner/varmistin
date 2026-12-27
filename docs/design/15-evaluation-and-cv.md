# 15 Itsearviointi, mittarit ja CV-tarina

Projekti päätyy CV:hen vain, jos tulokset on mitattu ja väitteet kestävät katselmoinnin. Siksi mittaus suunnitellaan ennen kuin riviä kirjoitetaan. Tavoitteet ovat tavoitteita; tuloksia ei ole ennen mittausta.

## 1. Väärennösbenchmark: demo-sovellus ja 12 syötettyä bugia

Demo: kevyt verkkokauppa (Astro + SQLite): kirjautuminen, tuotelista, ostoskori, kuponki SAVE20, tilausvahvistus, tiliasetukset. Seed-data pieni ja deterministinen. Sama sovellus on julkinen demo (jos julkaistaan) ja pysyy Varmistimen repossa.

Bugiperheet (jokainen oma haara samasta commit-pohjasta, 12 kpl):

1. Näytetty total 80,40, mutta tilaukselle tallennettu veloitus 100 (referenssin bugi).
2. Alennus näkyy ensin, katoaa sivun päivityksessä.
3. Kuponki hyväksytään väärällä kirjauskoolla väärin päin.
4. Kuponki hyväksytään myös negatiiviseen summaan tai väärään tuotteeseen.
5. Ostoskorin määrä ei päivity, kun tuote lisätään kahdesti.
6. Kirjautunut käyttäjä näkee toisen käyttäjän tilauksen (oikeusbugi).
7. Salasanan vaihto tallentuu, mutta vanha istunto jää voimaan.
8. API palauttaa 200 ja virheellisen JSON-rungon.
9. Tilausvahvistussivu näyttää väärän hinnan, vaikka tietokanta on oikein.
10. Lomakkeen validointi ohitetaan tyhjällä nimellä.
11. Laskun summa väärin, kun toimitusmaksu lisätään.
12. Näkyvä virheviesti puuttuu, kun maksu epäonnistuu.

Puhdas baseline = kaikki patchit pois. Jokaisella bugilla on yksi havaittava oire.

## 2. Protokolla

1. Jäädytä malli (id + parametrit), promptiversio ja benchmark ennen mittausta.
2. Aja jokaisesta patchista **generaattori samalla tuotantoputkella** (diff -> ChangeMap -> skenaariot) ja tallenna generoidut skenaariot sekä coverage-merkinnät ennen kuin yhtään ajoa ajetaan. Skenaarioita ei valita käsin eikä viritetä patchin mukaan.
3. Jäädytä generoidut skenaariot. Aja jokainen versio (puhdas + 12 bugia) kaksi kertaa tuoreessa skenaariokannassa (uusi kanta, seed, selainkonteksti).
4. Kirjaa CSV/JSON: run_id, patch_id, generated_scenarios, coverage, outcome, per-scenario outcome, aika, tokenit, kustannus, blocked/inconclusive-syyt.
5. Epäonnistuneet ja keskeytyneet ajot raportoidaan, ei pudoteta.

## 3. Mittarit ja kaavat

- **Generoinnin kattavuus** = patchit, joille generaattori tuotti vähintään yhden muutokseen osuvan skenaarion (riippumaton katselmoija merkitsee ennen ajoja) / 12.
- **Havaitsemisaste** = patchit, joiden run-outcome on `bugs` / 12. Toissijaisena raportoidaan `bugs` / katetut patchit.
- **False pass** = patchit, joiden outcome on `passed` / 12.
- **False bug** = puhtaan baselinen ajot, joiden outcome on `bugs` / puhtaan baselinen ajot.
- **Blocked-osuus, inconclusive-osuus, flaky-osuus** = osuus kaikista skenaarioajoista.
- **Mediaaniaika** ja **kustannus/ajo** (tokenit × live-hinta + laskenta). **Ihmisen muokkaamien skenaarioiden osuus** (generoitujen skenaarioiden approve-prosentti).

## 4. Tavoitteet (ei tuloksia)

Kattavuus 12/12, havaitsemisaste ≥ 10/12 (CV-bulletissa aina `__/12`), false pass = 0, puhdas baseline `passed` molemmilla kierroksilla, mediaaniaika < 60 s, kustannus < 0,05 EUR/ajo. Luvut ovat tavoitteita kunnes `docs/`-mittausraportti on olemassa.

## 5. Oikeat repot

| Repo | Mitä mitataan | Raja |
|---|---|---|
| private web pilot | web-sovelluksen polut (haku, tuote, tarjouspyyntö) | ei tuotantodataa eikä tuotantotunnuksia; testisanitized |
| private API/CLI pilot | docker-compose-ympäristö, API + UI, pytest rinnalla | staging-dataa ei kopioida; testifixturet |
| private firmware/CLI pilot | CLI/build-polku, palvelimen yksikkötason komennot (Docker command) | ei laitteen flashausta eikä oikeaa laitetta v1:ssä; laiteajo on jatkokortti |

## 6. Anti-gaming ja raportointi

- Skenaariot ja benchmark jäädytetään ennen ajoja (kohta 2); muutokset menevät uuteen versioon, ja molemmat tulokset raportoidaan.
- Riippumaton katselmoija näkee generoidut skenaariot, coverage-merkinnät ja tulokset ennen julkaisua. Patchit ja niiden sisältö tulevat julkisiksi julkaisun mukana, joten katselmoijan sokkous ei ole vaatimus; sen sijaan ratkaisee ennalta jäädytetyt skenaariot ja kaavat.
- Mallia, promptia tai kynnystä ei vaihdeta kesken mittausta. Epäonnistuneet ajot jäävät raporttiin.
- Tulosten on oltava uusittavia: `benchmark/` sisältää patchit, generoidut skenaariot ja ajokomennon.

## 7. Julkaisu

- **Edellytys:** Jannen päätös (PREMISE #5). Jos kyllä: MIT-lisenssi, julkinen repo `varmistin` (työnimi), demo-sovellus + benchmark + `result.json` mukana.
- Ei yksityistä koodia, ei yksityisiä tunnuksia, ei asiakasdataa. Julkinen demo on synteettinen. Jos julkaisua ei sallita, CV-väite perustuu sisäiseen mittausraporttiin eikä "kuka vain voi ajaa uudelleen" -väitettä esitetä.
- README englanniksi: mitä, arkkitehtuuri, 5 min quickstart, mitatut luvut, rajat. Kirjoitus (blogi/LinkedIn) suomeksi ja englanniksi; 2 min demo; arkkitehtuurikuva.

## 8. CV-materiaali (täytettävät kohdat)

Bulletit muodossa "mitä mittasin -> millä menetelmällä -> tulos". Tähdet ovat tyhjiä kunnes mitattu:

- FI: "Rakensin Varmistin-nimisen agenttisen QA-järjestelmän, joka generoi käyttäjäpolkuja koodimuutoksista, ajaa ne eristetyssä sandboxissa (selain, HTTP, CLI) ja tuottaa jokaisesta tuomiosta videon, kuvakaappaukset ja lokitodisteet. 12 syötetyn bugin benchmarkissa havaitsin __/12, false pass -osuus __ %, ja kustannus oli __ EUR/ajo."
- EN: "Built Varmistin, an agentic QA harness that generates user journeys from code changes, runs them in an isolated sandbox (browser, HTTP, CLI) and backs every verdict with video, screenshots and log evidence. On a 12-seeded-bug benchmark it detected __/12 with __% false passes at __ EUR/run."
- Lyhyt rivi: "Agenttinen QA-verifiointi (Python, Playwright, Docker, LLM-orkestrointi, evidence-first verdict-malli)."

Haastattelutarinat: (1) miksi evidence-first ja blocked != pass, (2) vaikein bugi: miksi deterministinen assertio + visio-judge eivät saa yhdessä valehdella, (3) mitattu tulos ja sen rajat.

**Ei saa kirjoittaa ennen mittausta:** nimiä, lukuja tai "vähensi bugeja" -väitteitä ilman `result.json`iä ja katselmoitua mittausraporttia. Julkinen "kuka tahansa voi ajaa" -väite vain jos repo on julkinen.

## 9. Miksi tämä on vakuuttava

Erotus "tein Playwright-skriptejä" -projektiin: arvostelukyky (evidence-first, blocked ei ole pass), mitattavuus (benchmark ja kaavat), moniajurisuus (web, HTTP, CLI), sisäverkossa toimiva kokonaisuus ja turvallinen sandbox. Kolme asiaa, jotka katselmoija voi itse tarkistaa reposta: skeemat, benchmark-tulokset, uusittava ajo.
