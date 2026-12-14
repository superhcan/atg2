# V-spel: förhandsregistrerade hypoteser och regler

Skrivet 2026-12-14, innan någon vpool-data (publika spelandelar före start) har analyserats.
Git-commitens tidsstämpel är beviset för att reglerna låstes före testet. **Ändra inte reglerna
efteråt.** Vill vi testa något nytt skrivs det som en ny hypotes längre ned, med datum.

## 1. Bakgrund (vad som redan är känt)

Data: 1 989 avgjorda V-spel (V3, V4, V5, V64, V65, V85) från mars–november 2026, med slutliga
spelandelar (`bet_distribution`) och slutodds (`final_odds`). Alla siffror nedan kommer från
träningsperioden mars–oktober (1 906 spel), där reglerna också utformades. Kommande vpool-data
är det riktiga testet.

Observation: den publika spelandelen avviker systematiskt från oddsmarknaden. Hästar som
spelas *mindre* än oddsen motiverar vinner oftare än andelen betalar för, och tvärtom.

## 2. Definitioner (per avdelning, bland ej strukna starter)

- `pub` = hästens andel av V-spelets publika spel (`betDistribution`, normaliserad till summa 1)
- `mkt` = (1 / vinnarodds) normaliserat till summa 1
- `ratio` = `mkt / pub` (över 1 = underspelad av publiken)
- `rk` = hästens rang efter `mkt` (1 = favorit)
- `win` = hästen vann avdelningen

## 3. Låsta regler

- **Regel B:** välj hästar med `rk <= 3` och `ratio >= 1.0`.
- **Regel C:** välj hästar med `rk <= 4` och `ratio >= 1.0`.
- Om en avdelning inte får någon häst väljs favoriten (`rk = 1`).
- Gäller V3, V4, V5 (primärt) samt V64, V65, V85/V75 (sekundärt).
- Mätpunkt: vpool-raden med `offset = 1` (1 minut före start). Saknas den används `offset = 5`.
  Dubbletter: första raden per (game_id, offset).

## 4. Hypoteser och mått

Primärt mått är **avdelningsvärdet**: `V = summa(win) / summa(pub)` över valda hästar,
poolat över alla avdelningar. Det är ett mycket mindre brusigt mått än ROI, och ROI i ett
V-spel är ungefär återbetalningen (V3/V4 ca 75 %, V5 ca 65 %) multiplicerad med
avdelningsvärdena. Konfidensintervall: bootstrap över spel (inte över hästar).

- **H1 (huvudhypotes):** Regel B och C ger `V > 1` på V3+V4+V5 poolat, mätt på andelar 1 minut före start.
  Förväntat värde från träningen: ca 1,25 (95 % KI 1,18–1,32).
- **H2 (negativ kontroll):** hästar med `ratio < 0.8` ger `V < 0.8`. Träning: 0,59–0,66.
- **H3 (sekundär):** samma riktning i varje enskild speltyp (V3, V4, V5 var för sig).
- **H4 (ROI, endast sekundär):** simulerad ROI med verkliga utbetalningar och nominella radpriser
  (V3 10 kr, V4 2 kr, V5 1 kr, V64/V65/GS75 1 kr, V75 0,60 kr, V85 0,50 kr, V86 0,25 kr).

Träningsresultat (avdelningsvärde, 95 % KI):

| Typ | Regel B | Regel C |
|---|---|---|
| V3 | 1,25 [1,18; 1,32] | 1,26 [1,20; 1,32] |
| V4 | 1,24 [1,18; 1,30] | 1,24 [1,19; 1,29] |
| V5 | 1,27 [1,20; 1,33] | 1,29 [1,24; 1,35] |
| V64 | 1,17 [1,07; 1,29] | 1,20 [1,10; 1,31] |
| V65 | 1,33 [1,11; 1,55] | 1,29 [1,09; 1,49] |
| V85 | 1,24 [1,03; 1,45] | 1,23 [1,05; 1,43] |

Träningens ROI (simulerad, nominella priser): V3 regel B +58 % [3; 123], regel C +75 % [16; 145];
V4 och V5 visar högt snitt men intervall som rymmer noll, och utan de tre bästa spelen blir ROI negativ.
ROI är för brusig för att avgöra något på månader. Se avsnitt 6.

## 5. Beslutsregler

Tidigast utvärdering när det finns minst **300 V3-spel och 300 V4-spel** med `offset = 1`
(ca 3–4 månader om bevakningen går som planerat).

- **Bekräftad:** nedre gränsen i KI för `V` är över 1,10 på V3+V4+V5 poolat, för minst en av regel B och C,
  och H2 håller.
- **Förkastad:** övre gränsen i KI är under 1,05, eller V är under 1.
- **Obeslutad:** allt annat. Samla mer data. Ingen förändring av reglerna.
- Ingen riktig insats på regelsystemet förrän H1 är bekräftad. ROI används inte som beslutsmått
  före minst 2 000 spel per typ (för V3 är standardfelet i ROI redan med 635 spel ca 30 procentenheter).

## 6. Kända svagheter (redovisas i förväg)

1. **Efterhandsurval.** Reglerna valdes bland ca 30 kombinationer (5 regler x 6 speltyper) på samma
   data som resultaten bygger på. De lyckade reglerna ligger nära varandra, men träffsiffrorna är optimistiska.
2. **Slutdata i träningen.** Träningen använder spelandelar och odds vid stängning. I realtid ser man
   andelar 1 minut före. Om de skiljer sig mer än jag räknat med, minskar kanten. Det är vad vpool-datan ska visa.
3. **Holdout för litet.** November (13:e november och bakåt) ger bara 29 V3-spel. Det går inte att avgöra något.
4. **Små potter.** V3-omsättning är i median ca 31 000 kr, nedre decilen ca 7 800 kr. En insats på 30 till 100 kr
   påverkar utbetalningen (utspädning sänkte simulerad ROI med ca 1 till 2 procentenheter, mer i de minsta potterna).
5. **Hög varians.** Träffprocenten per spel är 8–10 % för V3 med dessa regler. Månadsvis ROI ligger mellan -95 % och +250 %.
6. **Bortvalda spel.** 44 av 2 033 spel hade ingen komplett vinnardata i någon avdelning (bl.a. inställda) och ingår inte.

## 6b. Vad vi inte påstår

Vi påstår inte att kanten är verklig, att den går att tjäna pengar på, eller att den gäller för V75.
V75 återkom först 28 november och har bara ett par omgångar. Den testas på samma sätt när data finns.

## 7. Tillägg (ange datum)

### 2026-12-14 (kväll, före all vpool-data): praktisk speltidpunkt

Det är inte realistiskt att hinna lägga ett spel 1 minut före start. Därför gäller:

- **Primär mätpunkt för praktiskt bruk är `offset = 5` (5 minuter före start)**, med `offset = 15` som
  andra alternativ. `offset = 1` behålls som idealfall att jämföra mot.
- Testet körs alltså tre gånger, en gång per mätpunkt: reglerna B och C beräknas på andelar och odds vid
  mätpunkten, men utfallet (vilka hästar som vann) är det riktiga. Då mäter vi precis det en spelare kan göra.
  Kör: `python3 src/data/analyze_vpool.py --offset 5` (och `--offset 15`, `--offset 1`).
- Hypotesen och beslutsreglerna i avsnitt 4 och 5 är oförändrade och gäller för varje mätpunkt var för sig.
  En kant som bara finns vid `offset = 1` räknas som obekräftad för praktiskt bruk.
- Om `V` vid `offset = 5` är klart lägre än vid `offset = 1`, betyder det att andelarna rör sig för mycket
  sista minuterna för att reglerna ska gå att spela för hand.
- Inga regler ändras. Det är bara mätpunkten som preciseras.
