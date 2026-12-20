# Struttura del progetto

L'agente di gara è il pacchetto `cer/`. Nella cartella principale restano solo:

- `agente.py` e `prova_locale.py`, i due punti d'ingresso (gara e replay), che si lanciano dalla radice;
- `arena_client.py`, il client della regia, intatto: lo importano `agente.py` e gli esempi;
- `README.md` (regolamento della regia), `STRUTTURA.md`, `requirements.txt`, `.env.example`.

Gli esempi della regia sono in `strumenti/esempi/`, i test in `tests/`, i dati e le analisi in `dati/`.

## Avvio (comandi invariati)

```bash
.venv/bin/python agente.py                                         # gara (configurazione in .env)
.venv/bin/python prova_locale.py --fedele registrazioni/<id>       # replay fedele di una partita
.venv/bin/python prova_locale.py --fedele --spento registrazioni/<id>
.venv/bin/python -m unittest discover -s tests                     # test (nessuna rete, nessuna arena)
```

## Flusso di un turno

```
arena ──obs──▶ agente.py ──▶ cer/turno.py  Agente.decide (catena di ripiego, diario, registrazione)
                                 │
                                 ├─ cer/contesto.py        lettura, storia, meteo, previsione e semaforo di cassa
                                 ├─ cer/strategia/         decisione con le politiche (+ parametri di Gemini)
                                 └─ cer/sicurezza/         validazione contro limits e cassa ──▶ invio
```

Se un pezzo si rompe la catena scende di livello: completa → senza Gemini → senza offerte e campagne →
riserva (nessuna spesa, solo il minimo sociale). Il turno non si perde mai.

## Mappa del pacchetto

| Cartella / modulo | Cosa fa |
| --- | --- |
| `cer/config.py` | Config tipizzata (dataclass immutabile) con gli interruttori `USA_*` e i valori, letti da `.env`. `da_contesto(ctx)` e `interruttore(ctx, nome)` la leggono dal contesto del turno |
| `cer/comuni.py` | Accesso difensivo ai dati (`come_dict`, `come_lista`, `numero`, `data`, `limite`, `candidati`), `CATEGORIE`, `FASCE` |
| `cer/percorsi.py` | Cartella del repo e di `registrazioni/` |
| `cer/contesto.py` | Prepara il contesto del turno (ctx) e lo aggiorna dopo la decisione |
| `cer/turno.py` | `Agente`: catena di ripiego, Gemini, diario, eventi dell'arena |
| `cer/registrazione.py` | `Registro` dei file della partita, versione del codice, riduzione del diario |
| `cer/mercato.py` | Membri attesi, candidati puliti e stima della loro energia (`energia_candidato`), listini dei concorrenti, costo e valore di un listino, costanti fisiche |
| **osservazione e pulizia** | |
| `cer/osservazione/analisi.py` | Serie orarie pulite, kWh per fascia, tariffa, valore marginale del kWh |
| `cer/osservazione/lettura.py` | Lettura robusta dell'osservazione e limiti uniti a `match_start` (`USA_LETTURA`) |
| `cer/osservazione/meteo.py` | Riconoscimento del maltempo e valori a scenari (`USA_METEO`) |
| `cer/osservazione/storia.py` | Storia della partita, registro delle persone, fase e segnali (`USA_STORIA`) |
| **cassa e crisi** | |
| `cer/cassa/comune.py` | Cassa, fido, calendario dei turni, pavimento del ponte di inizio anno |
| `cer/cassa/previsione.py` | Prossimi tre saldi mensili, scenario base e prudente, con le stagioni |
| `cer/cassa/semaforo.py` | Semaforo verde/giallo/arancione/rosso, spendibile, budget a impegni (`USA_CRISI`) |
| `cer/cassa/disponibile.py` | Quanto si può spendere (formula della manche 1 o spendibile del semaforo) |
| `cer/cassa/libro_cassa.py`, `scenari_crisi.py` | Conto di cassa a ciclo chiuso e scenari di crisi (analisi offline) |
| **listino** | |
| `cer/listino/base.py` | Listino legato al valore marginale con la retention, ammorbidimento, tetti di spesa |
| `cer/listino/prezzi.py` | Listino di partenza, tenuta, limiti di variazione per voce (`USA_APERTURA`) |
| `cer/listino/premi.py` | Tetto ai premi sull'acconto atteso e tagli del semaforo (`USA_CRISI`) |
| **offerte e campagne** | |
| `cer/offerte/base.py` | Offerte a zaino e budget delle offerte (manche 1) |
| `cer/offerte/furto.py` | Offerte sul valore in avanti, soglia di vantaggio, tetto al membro (`USA_FURTO`) |
| `cer/offerte/valore.py` | Valore in avanti di un membro fino a fine partita |
| `cer/offerte/campagne.py` | Campagne in sonda (`USA_CAMPAGNE`) |
| `cer/offerte/ottimizza.py` | Zaino (Pyomo + GLPK se c'è, altrimenti greedy) |
| **sociale** | |
| `cer/sociale/minimo.py` | Minimo legale del fondo sociale |
| `cer/sociale/a_rate.py` | Sociale a rate (manche 1) |
| `cer/sociale/puntuale.py` | Sociale puntuale e rabbocco all'ultimo turno (`USA_SOCIALE`) |
| **strategia** | |
| `cer/strategia/decisione.py` | `decide` (il turno in codice) e `applica_proposta` (parametri di Gemini) |
| `cer/strategia/parametri.py` | Parametri che Gemini può spostare e i loro intervalli |
| `cer/strategia/politiche.py` | Politiche componibili (vedi sotto) |
| **sicurezza e validazione** | |
| `cer/sicurezza/validazione.py` | `valida` (ricostruisce la decisione da zero entro limits e budget), `decisione_riserva` |
| `cer/sicurezza/trappole.py` | Note-trappola dei candidati (`USA_ANTITRAPPOLA`) |
| **Gemini** | |
| `cer/gemini/agente_adk.py` | Agente ADK e istruzioni (Gemini sceglie solo parametri) |
| `cer/gemini/cadenza.py`, `consulta.py`, `gara.py` | Quando chiamare, riassunto senza testo libero, gara fra modelli |
| `strumenti/` | Cruscotto, misure di Gemini, verifica di equivalenza |
| `strumenti/esempi/` | Esempi della regia (`esempio_base.py`, `esempio_adk.py`), solo spostati |

## Cambiare strategia: le politiche

`cer/strategia/politiche.py` usa il pattern Strategy. La decisione del turno chiama sette politiche e non sa
quale c'è dietro:

| Politica | Manche 1 (`MANCHE_1`) | Manche 2 (interruttore) |
| --- | --- | --- |
| `stabilita_listino` | `listino_ammorbidito` (calo max 25% a turno) | `listino_tenuta_e_limiti` (`USA_APERTURA`) |
| `tetti_spesa` | `tetti_quota_incentivo` | uguale |
| `tetto_premi` | `nessun_tetto_premi` | `tetto_premi_su_acconto` (`USA_CRISI`) |
| `sociale` | `sociale_a_rate` | `sociale_puntuale` (`USA_SOCIALE`) |
| `budget_offerte` | `budget_quota_disponibile` | `budget_a_impegni` (`USA_CRISI`) |
| `offerte` | `offerte_a_zaino` | `offerte_sul_valore` (`USA_FURTO`) |
| `campagne` | `nessuna_campagna` | `campagne_in_sonda` (`USA_CAMPAGNE`) |

In gara le politiche vengono dagli interruttori (`politiche_da_config`). Per tornare alla strategia aggressiva
della manche 1 basta spegnere gli interruttori; per una variante si compone una nuova politica senza toccare il
resto, per esempio un tetto premi più largo:

```python
import dataclasses
from cer.strategia import politiche

def tetto_premi_largo(listino, analisi, obs, membri, par, ctx, info):
    ...  # modifica il listino sul posto

AGGRESSIVA = dataclasses.replace(politiche.MANCHE_1, tetto_premi=tetto_premi_largo, nome="aggressiva")
# poi in contesto: ctx["politiche"] = AGGRESSIVA (oppure una nuova voce in politiche_da_config)
```

I livelli dei premi stanno invece in `config.py` (`PREMI_SU_ACCONTO`, `PREMI_SU_ACCONTO_INVERNO`, `CALO_MAX_VOCE`,
`AUMENTO_MAX_VOCE`...) e si cambiano dal `.env` senza toccare il codice. Quanto Gemini può spingere sta in
`cer/strategia/parametri.py` (`INTERVALLI`).

## Verifiche

- `tests/test_regressione.py`: replay fedele della manche 1 a interruttori spenti 25/25, validatore severo al
  100% su tutte le partite, tempo per decisione.
- `tests/test_politiche.py`: composizione delle politiche, politiche passate nel contesto.
- `strumenti/equivalenza.py`: per un refactoring, decisioni e diari identici byte per byte fra due versioni su
  tutte le partite registrate, con interruttori spenti, accesi, misti e con `STRATEGIA=finale`. Oltre al replay
  e all'agente intero confronta i quattro piani della finale a rotazione, i riassunti per l'LLM e i conti del
  libro di cassa. L'ultima riga deve dire `file diversi 0, errori severi 0`.

```bash
git worktree add /tmp/prima main
.venv/bin/python strumenti/equivalenza.py impronta /tmp/prima /tmp/imp_prima
.venv/bin/python strumenti/equivalenza.py impronta . /tmp/imp_dopo
.venv/bin/python strumenti/equivalenza.py confronta /tmp/imp_prima /tmp/imp_dopo
```

## Convenzioni del codice

Il codice si legge senza glossario: nomi per esteso, in italiano, e funzioni brevi con una riga che dice cosa
ritornano. Le poche sigle rimaste sono quelle del progetto e valgono ovunque:

| Nome | Cos'è |
| --- | --- |
| `obs` | L'osservazione del turno, così come arriva dall'arena |
| `ctx` | Il contesto del turno preparato da `cer/contesto.py` (config, storia, meteo, cassa prevista, stato) |
| `cfg` | La `Config` (interruttori e valori) |
| `par` | I parametri della strategia validati (`cer/strategia/parametri.py`) |
| `info` | Il riepilogo del turno che finisce nel diario; le sue chiavi (`m_imm`, `k_pre`...) sono un formato su file e non si rinominano |
| `analisi` | L'`Analisi` del turno osservato (`cer/osservazione/analisi.py`) |

Altre regole seguite ovunque:

- energia per fascia: liste di 6 valori (fasce di 4 ore), sempre nei due canali `immissione` e `prelievo`;
- un numero che ha un significato ha un nome (costante in testa al modulo, con l'unità: `_EUR`, `_KWH`, `_GIORNI`);
- chi stima l'energia di un candidato usa `mercato.energia_candidato`, chi confronta due listini
  `mercato.valore_listino`: le formule stanno in un posto solo;
- ogni modifica che non deve cambiare il comportamento si verifica con `strumenti/equivalenza.py` (sopra).

## Strategia della manche finale (`STRATEGIA=finale`)

Con `STRATEGIA=finale` nel `.env` le politiche sono quelle di `cer/strategia/finale.py` e gli interruttori `USA_*`
vengono ignorati (`STRATEGIA=manche1` = la manche 1 pura; vuoto = interruttori come prima).

| Pezzo | Dove | Cosa fa |
| --- | --- | --- |
| Cassa e fido | `cer/cassa/fido.py` | Pavimento della cassa prevista per data (−4.000 € a fine marzo, −2.000 € aprile, −1.000 € maggio, poi 0), scenario peggiore −5.500 €, freno unico (−5.000 €, o sotto zero dopo maggio) |
| Listino | `finale.marginali`, `listino/pareggio.py`, `finale.rientro` | Marginali mediati su 3 turni e prelievo 8-16 minimo dall'apertura; pareggio del miglior rivale (80% del segmento a 1,05× / 1,2×); rientro sulla cassa prevista che taglia prima l'immissione nelle ore sature |
| Offerte | `finale.offerte_finale`, `cer/campana.py` | Valore in avanti di ogni candidato sulla campana oraria fino a fine partita, greedy sul guadagno marginale (zaino della manche 1 se manca la campana), veto sotto 1,2× il listino d'origine, accettazione misurata, bonus a livelli (290/150/20 €), conto atteso e peggiore |
| Piani | `finale.PIANI`, `finale.vincola_piano` | equilibrio (default del codice), presa, difesa, prudente: cambiano solo budget delle offerte, quota del pareggio e bonus sul margine; pavimento, freno e rientro restano. Vincoli applicati a ogni decisione: fino a fine maggio solo equilibrio o presa (apertura aggressiva come in manche 1), poi anche difesa (offerte al 75%), prudente solo con freno o cassa prevista a meno di 1.000 € dal pavimento |
| Sociale | `finale.sociale_finale` | 12% puntuale, minimo con cassa sotto zero, rabbocco all'ultimo turno |
| Validazione | `sicurezza/validazione.py` | Permanenza dal limite di match_start (max 3 €), budget del fido, anti-coincidenza con le note e nessuna leva al massimo |
| LLM | `gemini/stratega.py`, `gemini/consulta.a_cascata`, `gemini/gara.ripiego` | Lo stratega vede i quattro piani calcolati (solo numeri: offerte, kWh in avanti, quote di pareggio, cassa ai prossimi saldi, atteso contro reale del turno prima) e sceglie piano e permanenza con uno schema chiuso. Gara fra modelli → modelli più veloci → codice ("equilibrio" o l'ultima scelta), tutto nel tempo del turno |

Verifica: `tests/test_finale.py`, `tests/test_regressione.py` (configurazione "finale"), ciclo chiuso con
`libro_cassa.ciclo_chiuso(cartella, config.Config(STRATEGIA="finale"))`.

## Strategia aggressiva e what-if (`STRATEGIA=aggressiva`, branch `what-if`)

Scritta dopo la challenge per capire come sarebbe andata con un agente più aggressivo. Usa tutta
l'infrastruttura della finale (`cfg.finale` resta vero: contesto, fido, validazione, stratega) e sostituisce
tetti, pareggio e offerte con quelli di `cer/strategia/aggressiva.py`. I valori che cambiano (pavimenti del fido,
freno, bonus, quota dei premi) sono in `config.PRESET_AGGRESSIVA` e valgono per i campi che il `.env` non imposta;
`config.aggressiva()` dà la stessa configurazione per i replay.

| Pezzo | Cosa cambia rispetto alla finale |
| --- | --- |
| Offerte | Nessuno scarto della campana; valore in avanti con quota condivisa minima (la comunità cresce dai due lati); bonus 290 € alle industrie, 250 € alle altre aziende in un'altra CER, 100 € alle aziende libere, 20 € alle famiglie nei posti rimasti; veto a 1,2 come nella finale |
| Listino | Segmenti senza sovrapposizioni (produttori e industrie con l'immissione, PMI consumatrici col prelievo), sempre attivi; membri a 1,15 volte il miglior rivale, candidati a 1,5; spesa del pareggio al più metà dell'incentivo atteso, rifatta entro la cassa prevista; rientro proporzionale |
| Cassa | Pavimenti −4.500 € fino a maggio, −3.500 € fino ad agosto, −2.500 € a settembre, −1.000 € a ottobre; freno sotto −6.200 € |
| Parametri | Piano "presa" sempre; permanenza 0,1 €/mese sopra il miglior rivale (privati 1-2 €, imprese 0,5-1,5 €) |

`strumenti/what_if.py` rigioca ogni registrazione con una strategia e stima ingressi e uscite con un modello
tarato su tutte le altre registrazioni (uscite per rapporto col miglior rivale, accettazione delle offerte,
ingressi spontanei), poi energia condivisa, incentivo e cassa. La riga "giocata (modello)" applica lo stesso
modello alle decisioni giocate: confrontata con "vera" dice quanto sbaglia il modello.

```bash
.venv/bin/python strumenti/what_if.py                                   # tutte le registrazioni
.venv/bin/python strumenti/what_if.py registrazioni/m261220-daae3b --json /tmp/esito.json
```
