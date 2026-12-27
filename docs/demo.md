# 2 min demo

Tallenne: `docs/demo/varmistin-demo.webm` (110 s, 1280×800, VP9, äänetön, 6,8 MiB). Kuvaus ajetaan
benchmark-ajon kotihakemistoa vasten:

```bash
~/.varmistin/venv/bin/python scripts/record-demo.py --home benchmark/.work/round1/home
```

Skripti käynnistää `varmistin serve` -palvelimen itse, rekisteröi ajojen repon kotihakemiston
`repos.yaml`iin ja näyttää Skenaariot-sivulla `benchmark/frozen/`-kirjaston. Tallenne on kuvattu
kierroksen 1 tuloksista (13 ajoa, 24 jäädytettyä skenaariota). Tallenne on v1:n ajoista; uusimmat
luvut ovat `docs/measurement-report-v3.md`:ssä eikä tallennetta ole uusittu tässä vaiheessa.

Selostus (110 s, aikaleimat mitattu tallenteesta):

| Aika | Kuva | Selostus |
|---|---|---|
| 0:00-0:13 | Ajot-lista | "Varmistin ajaa käyttäjäpolut Docker-sandboxissa ja tuomitsee ne todisteilla. Jokaisella rivillä on tulos ja kesto; revisio on sama jäädytetty commit." |
| 0:13-0:40 | bug-ajo avautuu, kriteeritaulukko | "Tämä ajo on benchmarkin bugiversio: sama kauppa, yksi syötetty bugi. Jokainen kriteeri näyttää EARS-lauseen, odotetun arvon ja havaitun arvon, ja punainen rivi osoittaa todistetiedostoon levyllä." |
| 0:40-1:00 | fix-prompt.md | "Jokaisesta bugista syntyy fix-prompt: revisio, patchin tiiviste, repro-komento ja skenaarion askeleet. Se on sama teksti, jonka agentti saa handoffissa." |
| 1:00-1:12 | kuvat, video, trace, HTTP-loki | "Kuvakaappaukset, video, hidastettu video-short ja trace ovat samasta ajosta. Ne avautuvat selaimessa ilman erillistä työkalua." |
| 1:12-1:30 | Skenaariot | "Skenaariot ovat hyväksytty kirjasto. Benchmarkissa nämä 24 skenaariota jäädytettiin committiin ennen ajoja, joten tulosta ei voi virittää jälkikäteen." |
| 1:30-1:50 | Ajot-lista | "Tulos on koneellinen: passed, bugs, blocked tai inconclusive. Epäselvä tapaus ei ole koskaan läpäisy." |

Rajaukset mainitaan, jos demo jatkuu: ei laiteohjelman flashausta, ei sarjaporttia, ei
mobiiliajuria. Demo-kaupan data on synteettistä. Kustannus-sarake näyttää tässä ajossa "—", koska
yksikään generoitu kriteeri ei ollut visuaalinen eikä visio-judgea siksi kutsuttu (ks.
`docs/measurement-report.md`).
