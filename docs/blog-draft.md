# Blogiluonnos: miksi QA-agentti ei saa sanoa "passed" ilman todistetta

Luonnos. Luvut ovat mitatut 24.12.2026 (`benchmark/v3/result.json`,
`docs/measurement-report-v3.md`); v1:n ja v2:n luvut ovat niiden omista raporteista
(`docs/measurement-report.md`, `docs/measurement-report-v2.md`). Tässä ei ole nimiä eikä
"vähensi bugeja" -väitteitä; luvut ovat raakoja ja raot kirjataan.

## FI

Otsikko: **Agentti, joka ei voi huijata itseään: todiste-first QA-putki**

Ingress: Koodaava agentti voi sanoa "valmis" milloin tahansa. Rakensin QA-putken, jossa
jokainen tuomio osoittaa tiedostoon levyllä ja epäselvä tapaus ei ole koskaan läpäisy.

1. Lähtökohta: PR:n kommentti "tests pass" ei kerro, mitä käyttäjän polkua kokeiltiin.
   Referenssinä CodeRabbit Verify, mutta self-hosted ja ilman SaaS-riippuvuutta.
2. Putki: diff -> ChangeMap -> LLM ehdottaa skenaariot -> portti (skeema + lint) -> Docker
   -sandbox (selain, HTTP, CLI) -> tuomio -> video, kuvat, trace, lokit.
3. Vaikein kohta: tuomio. Koneellinen tarkistus ratkaisee aina ensin. Visio vastaa vain
   visuaalisesta kriteeristä ja vain jos kuva on olemassa. `blocked` ja `inconclusive` eivät
   ole läpäisyjä.
4. Mittaus: 12 syötettyä bugia ja puhdas baseline, kaksi kierrosta, skenaariot jäädytetty
   ennen ajoja. Kolme versiota samasta protokollasta. V1: kattavuus 11/12, havaitseminen 10/12,
   false pass 2/12, ja puhdas baseline merkitsi 13 skenaariota bugeiksi, koska generaattori
   kirjoitti väärät odotusarvot. V2 sai kattavuuden 12/12:een ja false passin nollaan, mutta
   baseline oli yhä kuuden kriteerin verran rikki: oikea luku väärästä elementistä tai locator,
   joka ei osu riviin. V3 ajaa jokaisen kriteerin muuttumattomalla pohjalla ennen jäädytystä ja
   pudottaa ne, jotka eivät läpäise sitä: kattavuus 12/12, havaitseminen 12/12, false pass 0/12,
   puhdas baseline `passed`, 41,8 s ja 0,000147 EUR per ajo. Raot kirjataan raporttiin, ei
   piiloteta.
5. Mitä jäi ulos: laiteohjelman flash, sarjaportti, mobiiliajuri, automerge. Yhden käyttäjän
   reader/writer-token, ei roolihallintaa.
6. Mitä lukija voi tarkistaa itse: skeemat, patchit, jäädytetyt skenaariot ja ajokomento.

Lopetus: todiste-first ei tee agentista älykkäämpää. Se tekee agentin virheistä näkyviä.

## EN

Title: **An agent that cannot fool itself: an evidence-first QA pipeline**

Lead: A coding agent can call any task done. I built a QA harness where every verdict points
at a file on disk and an unclear case is never a pass.

1. Starting point: "tests pass" in a PR comment does not say which user journey was exercised.
   The reference was CodeRabbit Verify, but self-hosted and without a SaaS dependency.
2. The pipeline: diff -> ChangeMap -> the LLM proposes scenarios -> gate (schema + lint) ->
   Docker sandbox (browser, HTTP, CLI) -> verdict -> video, screenshots, trace, logs.
3. The hard part: the verdict. A mechanical check always decides first. Vision answers only a
   visual criterion and only when the screenshot exists. `blocked` and `inconclusive` are not
   passes.
4. Measurement: 12 seeded bugs and a clean baseline, two rounds, scenarios frozen before the
   runs. Three versions on the same protocol. v1: coverage 11/12, raw detection 10/12, false
   passes 2/12, and the clean baseline flagged 13 scenarios as bugs because the generator wrote
   wrong expected values. v2 reached coverage 12/12 and zero false passes, but the baseline was
   still broken by six criteria: a right number read from the wrong element, or a locator that
   never matched a row. v3 runs every criterion on the unmodified tree before the freeze and
   drops the ones that do not pass there: coverage 12/12, detection 12/12, false passes 0/12,
   the clean baseline `passed`, 41,8 s and 0,000147 EUR per run. Gaps are reported, not hidden.
5. Out of scope: firmware flashing, serial port, mobile driver, automerge. One reader/writer
   token, no role management.
6. What a reader can check: schemas, patches, frozen scenarios and the run command.

Close: evidence-first does not make the agent smarter. It makes the agent's mistakes visible.

## LinkedIn-versio (lyhyt)

Rakensin Varmistin-nimisen QA-putken: koodimuutoksesta syntyy käyttäjäpolkuja, ne ajetaan
eristetyssä Docker-sandboxissa ja jokainen tuomio tallentaa videon, kuvat ja lokit. 12 syötetyn
bugin benchmarkissa havaitseminen on 12/12 ja false pass 0/12, puhdas baseline pysyy puhtaana ja
ajo kestää mediaanina 41,8 s. Siihen meni kolme mittausversiota: ensimmäisessä generaattori
kirjoitti väärät odotusarvot ja benchmark paljasti ne, viimeisessä jokainen kriteeri ajetaan
muuttumattomalla pohjalla ennen jäädytystä. Julkaisen luvut ja raot, en vain osumia.
#QA #Playwright #Docker #LLM
