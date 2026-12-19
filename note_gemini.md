# Gemini nell'agente: configurazione, problemi trovati, scelta del modello

Note del 19/12 pomeriggio. Tutte le prove sono state fatte **solo contro Gemini**, mai contro l'arena,
usando un turno di dati finti e, per il confronto finale, il riassunto e lo schema dei parametri della
strategia di Leonardo (`strategia.py` + `gestore_cer/`).

## In breve

- Modello consigliato: **`gemini-3.5-flash-lite`**, risposta in circa **0,8 s** passando da ADK.
- Va bene anche `gemini-3.1-flash-lite` (circa 1,3 s), che è l'impostazione attuale.
- **Da evitare i Flash non-lite** (`gemini-3.5-flash`, `gemini-3.8-flash`, …): lenti (25-40+ s) e,
  sul livello gratuito, limitati a **20 richieste al giorno**. Una manche ha 15 turni.
- ADK resta: non era lui la causa della lentezza.
- Se Gemini non risponde in tempo, l'agente decide comunque con la strategia in codice: il turno non si perde.

## Come si attiva

Tutto passa dal file `.env`, che è fuori da git e non va mai committato perché contiene token e chiave.

```
USA_GEMINI=1
GOOGLE_GENAI_USE_VERTEXAI=0
GOOGLE_API_KEY=...            # chiave del progetto "CER Arena - GDG Brescia EffAI"
ARENA_MODEL=gemini-3.5-flash-lite
GEMINI_RAGIONAMENTO=low       # facoltativo, predefinito low
```

Per verificare credenziali e modello con una sola chiamata:

```
.venv/bin/python prova_gemini.py
```

Se stampa `Gemini FUNZIONA` è tutto a posto. Errori tipici:

| Errore | Causa probabile |
|---|---|
| `No API key was provided` | manca `GOOGLE_API_KEY` nel `.env` |
| 403 `PERMISSION_DENIED` | chiave di un altro progetto, oppure modalità Vertex senza API abilitata |
| 404 `NOT_FOUND` | nome del modello sbagliato |
| 429 | superato il limite di richieste (vedi sotto) |
| 503 `UNAVAILABLE` / "high demand" | modello sovraccarico: usare un Flash Lite |

La modalità Vertex (`GOOGLE_GENAI_USE_VERTEXAI=1`) con questa chiave oggi risponde 403, perché sul
progetto l'API Vertex AI non è abilitata. Non serve: l'API Gemini normale funziona.

## Cosa è successo: la ricerca della lentezza

1. **Primo sintomo**: con `gemini-3.5-flash` ogni turno richiedeva 50-60 secondi, oppure andava in timeout.
2. **Prima ipotesi, sbagliata**: un errore nei log di ADK
   (`No module named 'opentelemetry.util.genai'`). Il pacchetto mancava davvero e ora è in
   `requirements.txt` con versioni compatibili con ADK 2.17. Però dopo la correzione la lentezza è rimasta.
3. **Seconda prova**: una chiamata diretta a Gemini, senza ADK, impiegava 11 secondi. Sembrava che la colpa fosse di ADK.
4. **Prova con i tempi di ogni passaggio dentro ADK**: ADK fa partire la chiamata in **0,2 s**.
   Dopo **33 s** Google risponde `503 This model is currently experiencing high demand`.
   **La colpa era del modello sovraccarico**, non di ADK.
5. **La pagina dei limiti del progetto** lo conferma: per "Gemini 3 Flash" il picco era 7 richieste al
   minuto su un limite di 5, quindi eravamo oltre la quota.
6. Passando a un Flash Lite la risposta scende a circa 1 secondo.

Abbiamo limitato anche il ragionamento del modello (`thinking_level=low`): la risposta resta breve e il
tempo prevedibile.

## Confronto dei tempi

Stesso turno, stesso riassunto e stesso schema `Parametri` della strategia di Leonardo, chiamate via ADK.

| Modello | Prove | Tempo medio | Peggiore | Riuscite | Token (in / out) |
|---|---|---|---|---|---|
| **gemini-3.5-flash-lite** | 3 | **0,8 s** | 0,8 s | 3/3 | 852 / ~115 |
| gemini-3.1-flash-lite | 3 | 1,3 s | 1,5 s | 3/3 | 852 / ~135 |
| gemini-3.8-flash | 1 | 24,4 s | 24,4 s | 1/1 | 852 / 120 |
| gemini-3.5-flash | 1 | oltre 40 s | timeout | 0/1 | – |

Le risposte dei modelli che hanno risposto si somigliano: aggressività tra 0,5 e 0,65, fase `auto`,
quota sociale circa 8%. Il confronto misura solo **la velocità**. Per dire quale modello decide meglio
servono partite vere.

## Limiti del livello gratuito

La chiave è sul **livello gratuito** del progetto. Dalla console (Gemini API → limiti di frequenza):

| Modello | Richieste/minuto | Richieste/giorno |
|---|---|---|
| Gemini 3.1 Flash Lite | 15 | 500 |
| Gemini 3.5 Flash Lite | 15 | 500 |
| Gemini 3 / 3.6 / 3.8 Flash | 5 | 20 |

Cosa significa per noi:

- una manche usa circa **1 richiesta per turno**, cioè 15 per manche. Con un Flash Lite il margine è ampio;
- **la quota è per progetto**: se più persone del team usano chiavi dello stesso progetto, la consumano
  insieme. Durante una manche nessuno deve fare test con la stessa chiave, per non superare le 15 richieste al minuto;
- **i 30 € dati dagli organizzatori** probabilmente diventano utilizzabili solo attivando la fatturazione
  sul progetto (Fatturazione nella console Google Cloud). Con la fatturazione i limiti salgono molto.
  Per i Flash Lite non serve.

Costo: circa 850 token in ingresso e 130 in uscita per turno, frazioni di centesimo anche a pagamento.

## Come si comporta l'agente in gara

1. `strategia.decide(obs)` calcola la decisione in codice.
2. Se `USA_GEMINI=1`, Gemini riceve un riassunto **solo numerico**, senza i testi liberi `nota`,
   `avvisi` e `motivo`, dove possono esserci trappole. Restituisce i parametri della strategia.
3. `strategia.applica_proposta` ricalcola la decisione con quei parametri.
4. `sicurezza.valida` taglia ogni valore fuori dai limiti dell'arena e dal budget di cassa.
5. Se Gemini sbaglia o non risponde entro **metà del tempo del turno**, si usa la decisione in codice.

Ogni turno viene registrato in `registrazioni/<manche>/`, incluso `diario_XXX.json` con chi ha deciso
(`codice`, `gemini` o `riserva`), la motivazione di Gemini e le eventuali correzioni. Il cruscotto
(`cruscotto.py`) lo mostra.

## Cose da fare / decidere

- [ ] Passare a `gemini-3.5-flash-lite` nel `.env` di chi farà girare l'agente (e come predefinito in `gestore_cer/agent.py`).
- [ ] Dopo il merge: `pip install -r requirements.txt` per il pacchetto di telemetria.
- [ ] Decidere se attivare la fatturazione per usare i 30 €. Non serve per i Flash Lite.
- [ ] Durante le manche: un solo agente collegato e nessun test con la stessa chiave.
