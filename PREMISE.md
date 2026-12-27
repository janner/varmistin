# PREMISE — Varmistin

Olettamat, joiden päällä suunnitelma seisoo. Merkintä: brief (Jannen pyyntö), oma tulkinta, avoin.

| # | Oletus | Lähde | Tila |
|---|---|---|---|
| 1 | Nimi Varmistin on työnimi | oma ehdotus | avoin, voi vaihtua |
| 2 | Sisäverkko = Hermes LXC + Docker + Proxmox + tailnet; ei pilvisandboxia | brief + infra | vahvistettu |
| 3 | V1 kattaa web/HTTP/CLI-työt Dockerissa; laite/ESP32 vain build/CLI, ei flashausta | brief + oma tulkinta | vahvistettu 23.12.2026 |
| 4 | Oma järjestelmä, koska CodeRabbit Verify on cloud-only | R1 | vahvistettu |
| 5 | Julkinen repo MIT-lisenssillä, demo ja benchmark mukana | oma suositus | vahvistettu 23.12.2026 |
| 6 | Pilottijärjestys: demo-kauppa -> private CLI pilot -> web-pilot -> private firmware/CLI pilot CLI | oma suositus | vahvistettu 23.12.2026 |
| 7 | Auto-run PR:n avautuessa päälle (private), auto-handoff kanbanille aluksi pois | oma suositus | vahvistettu 23.12.2026 |
| 8 | Generointi ja visio-judge OpenRouterilla (data deny + ZDR); paikallinen Strata vain tekstille; hinnat 23.12.2026 | R3 + config | tarkistettava ennen ajoa |
| 9 | Ei tuotantodataa, ei tuotantotunnuksia, ei salaisuuksia evidenceen | R4 + käytäntö | vahvistettu |
| 10 | 12,5 työpäivää + 2 pv puskuri, yksi tekijä + Hermes-avustaja | arvio | tarkistetaan vaiheissa |
| 11 | Docker toimii LXC:ssä ja `--internal`-verkko testataan vaiheessa 1 | R3 | osittain testattu |

## Viisi kysymystä, jotka voivat kumota suunnitelman

1. Jos julkinen julkaisu kielletään, säilyykö CV-arvo? (Demo ja benchmark voitaisiin silti julkaista erikseen.)
2. Jos web-pilotti on ensimmäinen pilotti, kasvaako ympäristöriski yli 2 päivän?
3. Jos private firmware/CLI pilot pitää saada mukaan laitetestaukseen v1:ssä, riittääkö CLI vai tarvitaanko sarjaporttiadapteri?
4. Jos PR-auto-run ei saa olla oletuksena päällä, onko "kaikessa koodityössä" enää uskottava ilman komentoa?
5. Jos cloud-LLM:iä ei haluta lainkaan, hyväksytäänkö että visiokriteerit ovat pysyvästi `inconclusive` ja generointi heikkenee?


## Päätökset lukittu 23.12.2026 ("oletukset ok")

1. Julkinen repo MIT-lisenssillä: kyllä. Demo ja benchmark julkaistaan; yksityiset pilottireseptit ja sisäiset pilotit yksityisinä. Julkinen push vain erikseen luvalla.
2. Pilottijärjestys: demo-kauppa -> private CLI/API pilot -> web-pilot -> private firmware/CLI pilot CLI.
3. Autonomia: auto-run PR:n avautuessa päälle private-repoille; auto-handoff kanbanille pois (fix-prompt syntyy aina) ensimmäisten 20 bugin ajan.
