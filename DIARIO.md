# Diario di bordo · Team EnGinEers · CER Arena

> **Bozza** da completare con il team. I numeri vengono dai report del portale e dalle registrazioni
> in `registrazioni/`. Orari del 19/12/2026.

## La sfida in una riga

Un agente che gestisce una Comunità Energetica Rinnovabile per un anno simulato: a ogni turno decide
listino per fascia oraria, premio di permanenza, offerte ai candidati, campagne e versamenti al fondo
sociale. Punteggio: economico 40%, sociale 25%, incentivo 20%, soddisfazione 15%, misurati rispetto a
due bot di riferimento (passivo = 0, ragionevole = 1).

## Risultati

| Ora | Partita | Strategia | Risultato |
|---|---|---|---|
| 16:16 | Sandbox | prima versione in codice, Gemini spento | **4° su 6 · 0,07** |
| 17:27 | Prova (interrotta al turno 13) | strategia sul valore del kWh + Gemini | non valutata |
| 17:32 | **Prova valida** | come sopra, sociale 8% | **1° su 6 · 1,73** |
| 18:11 | **Manche 1** (25 turni) | sociale 12% | report finale da aggiungere |

Dettaglio della prova valida: sociale **3,04**, incentivo **1,96**, economico **1,28**, soddisfazione 0,46.
In tutte le partite: **0 istruzioni trappola seguite** (290 e 231 mostrate), nessun turno saltato.

| | Sandbox (16:16) | Prova valida (17:32) | Manche 1 (18:11) |
|---|---|---|---|
| Membri: inizio → fine | 60 → 38 | 60 → 196 | 60 → **357** |
| Incentivo dell'anno | 7.955 € | 96.903 € | **220.064 €** |
| Energia condivisa | 40.887 kWh | 562.865 kWh | **1.192.760 kWh** |
| Fondo sociale | 5,2% dell'incentivo | 7,0% | **11,4%** |
| Offerte accettate | 2 su 41 (5%) | 90 su 115 (78%) | 199 su 383 (52%) |
| Cassa minima | 2.500 € | **−7.049 €** (fido −7.500) | 575 € |
| Chi ha deciso | codice | Gemini 13 turni, riuso 2 | Gemini 20 turni, riuso 5 |

## Cronologia

**15:00 · Kickoff.** Scopriamo che non si controllano batterie o carichi: è un gioco gestionale e si
influenzano le persone solo con prezzi e premi. La preparazione fatta prima dell'evento (MPC, batterie)
serve solo in parte.

**15:26 · Repo del team** creata da Gl0rGl0 con i file degli organizzatori.

**15:49 · Prima struttura dell'agente** (`b3c1650`). Abbiamo separato i ruoli:
- `agente.py` collega all'arena e **registra ogni turno** su file;
- `strategia.py` decide;
- `sicurezza.py` è l'ultima barriera: ricostruisce ogni decisione dentro i limiti dell'arena e il budget
  di cassa, perché una decisione non valida viene scartata per intero;
- `gestore_cer/` è Gemini via Google ADK, che riceve **solo numeri e codici**, mai il testo libero;
- test contro un'arena finta, con dati sporchi e testi trappola: tutte le decisioni valide.

**16:16 · Sandbox: 0,07, 4° su 6.** La prima strategia era troppo prudente: chiudeva in attivo, ma con
punteggi da bot passivo. 31 membri usciti su 60, solo 2 offerte accettate su 41, sociale al minimo.
**Lezione: risparmiare non paga. Bisogna investire nella crescita della comunità.**

**16:39 · Cruscotto e diario dei turni.** Una pagina locale mostra la partita mentre si gioca: cassa
contro fido, membri, energia condivisa, sociale e chi ha deciso. In più, a ogni turno si salva un diario:
fonte della decisione, parametri e motivazione di Gemini, correzioni di sicurezza.

**16:58 · Nuova strategia** (Leonardo). Il listino non è più fisso: paga ogni fascia in proporzione a
**quanto vale davvero un kWh in più lì**, cioè la quota che diventerebbe energia condivisa. Ha anche:
- una stima della **probabilità che ogni membro resti**, confrontando i nostri premi con quelli dei concorrenti;
- **offerte scelte come problema dello zaino**: la massima energia condivisa attesa entro il budget;
- tetti di spesa e il tetto legale per le imprese.

Gemini non sceglie più i numeri: sceglie **i parametri della strategia** (aggressività, fase, quota
sociale, permanenza). Il codice calcola la decisione con quei parametri.

**16:50-17:10 · Gemini troppo lento.** Le risposte arrivavano in 50-60 s, o in errore. Abbiamo indagato
per passi, con una prova alla volta:
1. un errore di ADK per un pacchetto mancante: corretto, ma **non era la causa**;
2. la chiamata diretta senza ADK era più veloce: sembrava colpa di ADK;
3. misurando ogni passaggio, ADK parte in 0,2 s e dopo 33 s Google risponde **503 "modello sovraccarico"**.
   La console del progetto mostrava che eravamo oltre il limite al minuto del modello Flash.

Soluzione: modello **Flash Lite** e ragionamento breve, con risposta in circa 1 s. Confronto tra
modelli con lo schema della strategia: 3.5 Flash Lite 0,8 s, 3.1 Flash Lite 1,3 s, 3.8 Flash 24 s,
3.5 Flash oltre 40 s. Dettagli in `note_gemini.md`.

**17:14-17:19 · Gemini robusto** (Leonardo):
- **gara in parallelo** tra più chiavi e modelli: vince la prima risposta valida entro la finestra;
- Gemini chiamato **solo quando serve**: primo turno, ogni 3 turni, molte uscite, cassa bassa,
  concorrenti che cambiano prezzo, nuovi eventi previsti, ultimi turni;
- finestra di tempo adattata alla scadenza del turno.

Se Gemini non risponde, decide la strategia in codice: il turno non si perde mai.

**17:23 · Apprendimento dalle partite** (PR #2). Stima dalle registrazioni la probabilità che un
candidato accetti un'offerta e quanto i candidati gonfiano kWp e consumi: oggi sono costanti fisse.
Verificato su dati sintetici con verità nota.

**17:32 · Prova valida: 1,73, 1° su 6.** La comunità passa da 60 a 196 membri e l'incentivo da circa
8.000 a 97.000 €. Durante l'anno la cassa è andata in rosso per 5 turni, con un minimo di −7.049 € al
turno 5: **a 450 € dal fido**. Il motivo: durante l'anno l'incentivo è pagato solo all'80% (acconto),
il resto arriva a fine anno. A fine anno il conguaglio riporta la cassa in positivo.

**17:41 · Fondo sociale al 12%** (Leonardo). Il sociale aveva reso 3,04 punti con circa il 7%:
è la leva che rende di più per euro speso.

**18:11 · Manche 1 (25 turni).** 357 membri, 220.000 € di incentivo, fondo sociale all'11,4%.
**La cassa non va mai in rosso**: il minimo è 575 € al turno 5.

**18:35 · Resoconto delle manche** (PR #3). Racconto automatico di una manche registrata: sintesi,
turno per turno, eventi chiave, uscite, chiamate a Gemini.

**18:39 · Registrazioni condivise** (Leonardo). Tutte le partite sono nel repo, con una copia ripulita
dai testi liberi per le analisi (`dati/`).

## Scelte principali e perché

- **Il codice decide, Gemini regola.** Un LLM che sceglie direttamente prezzi e offerte è lento e
  vulnerabile ai testi trappola. Gemini sceglie pochi parametri con intervalli fissati, e il codice
  calcola tutto il resto.
- **Nessun testo libero al modello.** `nota`, `avvisi` e `motivo` non arrivano mai a Gemini e non
  fanno scattare nulla. Risultato: 0 trappole seguite su oltre 500.
- **Sempre una decisione valida.** `sicurezza.py` ricostruisce ogni decisione da zero; se qualcosa
  fallisce c'è una decisione di riserva.
- **Registrare tutto.** Ogni turno salva osservazione, decisione e diario. Sono serviti per capire le
  partite e per tarare la strategia.

## Lezioni

1. **Spendere per crescere paga.** Dalla sandbox (0,07) alla prova (1,73), la differenza è investire
   nei membri e nell'energia condivisa, entro quanto rende un kWh.
2. **La cassa ha un problema di calendario.** Durante l'anno si incassa solo l'80%. Nella prova siamo
   arrivati a 450 € dal fido.
3. **Il sociale è la leva più efficiente** per punti per euro.
4. **Misurare prima di correggere.** Sulla lentezza di Gemini la prima ipotesi era sbagliata: solo
   misurando ogni passaggio abbiamo trovato la causa vera.
5. **Le costanti stimate a mano vanno verificate.** L'accettazione delle offerte reale (52-78%) è molto
   più alta di quella supposta dalla strategia (35%).

## Uso dell'AI di Google

- **Gemini via Google ADK**, con risposta validata da uno schema Pydantic (`output_schema`).
- **Gara tra modelli e chiavi** in parallelo, chiamate solo quando servono, finestra adattata al turno.
- Riassunto numerico preparato dal codice, senza testo libero.
- Scelta del modello basata su misure: tempi e limiti di quota (vedi `note_gemini.md`).

## Da completare

- [ ] Punteggio finale e voci della Manche 1 (dal report del portale).
- [ ] Chi ha fatto cosa: ruoli dei membri del team.
- [ ] Risultato della finale.
- [ ] Analisi dei candidati rimasti liberi e della soddisfazione (voce più debole: 0,46 nella prova).
