# CER Arena · Guida per chi presenta

## Prima delle slide

Parti da questa domanda. Se a mezzogiorno abbiamo già energia in abbondanza, perché dovremmo pagare per averne ancora? Potremmo spendere meglio gli stessi soldi convincendo un’impresa a consumare a quell’ora.

### Come nasce il ricavo

- **CER** significa Comunità Energetica Rinnovabile. I produttori immettono energia in rete, i consumatori ne prelevano. Un prosumer fa entrambe le cose. Una batteria può spostare nel tempo l’energia disponibile.
- **Potenza ed energia.** I kWp indicano la potenza di picco dei pannelli. I kWh misurano quanta energia viene prodotta, immagazzinata o consumata. I pannelli producono anche energia che il proprietario usa direttamente. Nel gioco interessa la parte che arriva in rete.
- **Energia condivisa.** Per ogni ora si prende il minore fra i kWh immessi e prelevati da tutti i membri. Si sommano poi i risultati orari. Se produciamo a pranzo e consumiamo di sera perdiamo quell’abbinamento. Il profilo delle due curve nell’arco della giornata è ciò che nel codice chiamiamo “campana”.
- **Incentivo.** La CER riceve una tariffa per ogni kWh condiviso. La tariffa dipende dalla dimensione degli impianti e dal prezzo dell’energia. Il prezzo di mercato nelle previsioni è in €/MWh, i premi che decidiamo sono in €/kWh. Un MWh vale 1.000 kWh.
- **Valore marginale.** Con 100 kWh immessi e 30 prelevati, altri 40 kWh di consumo simultaneo generano 40 kWh condivisi in più. Altri 40 di sola immissione in quell’ora ne generano zero. Con una tariffa ipotetica di 0,20 €/kWh, nel primo caso maturiamo 8 € in più.

### Le cinque scelte dell’agente

| Scelta | Come funziona | Effetto e costo |
|---|---|---|
| Listino | Premi in €/kWh per immissione e prelievo, distinti per imprese e privati e per sei fasce di quattro ore | Può spostare consumi e rendere conveniente restare. Paghiamo tutti i kWh premiati, anche quelli che non aumentano la condivisione. |
| Permanenza | Importo mensile per ogni membro della categoria | Può ridurre le uscite. Aumentarlo di 1 € per 200 persone costa 200 € ogni mese. |
| Offerte | Bonus di ingresso per uno specifico candidato | Se accetta, il bonus si paga a rate. Per valutarlo contano il margine previsto e quanto tempo resterà. |
| Campagne | Tipo di candidato, numero di contatti e puntata | Si spende per raggiungere possibili nuovi membri. Un contatto non garantisce un’adesione. |
| Sociale | Versamento al fondo sociale | Riduce la cassa e aumenta il totale valutato nella componente sociale. |

Il listino e la permanenza restano in vigore fino alla modifica. Le altre scelte si fanno turno per turno. Il calendario è simulato. Abbiamo avuto 60 secondi per decidere nelle prove da 15 turni e 30 secondi nelle manche da 25.

**Esempio da ricordare.** Se premiamo a 0,05 €/kWh tutti i 70 kWh prelevati nell’esempio, spendiamo 3,50 €. Se prima il premio era zero, degli 8 € aggiuntivi restano 4,50 € prima degli altri costi. Per decidere se l’offerta conviene dobbiamo stimare quanta energia in più nascerà davvero.

### Come leggere il conto della CER

- **Capitale e cassa.** Partiamo con 2.500 €. La cassa fotografa i soldi disponibili in quel momento. Un incentivo già maturato può essere ancora da incassare.
- **Acconto e conguaglio.** Durante l’anno arriva l’80% dell’incentivo. A fine anno si regola il saldo con le eventuali rettifiche. Non sommare di nuovo l’incentivo maturato ad acconto e conguaglio.
- **Fido e debito.** Il fido di 7.500 € è il margine di credito concesso dall’Arena. Usarlo significa andare in debito e sostenere interessi. Se chiudiamo insolventi il punteggio totale non può superare zero. La nostra strategia impone soglie più prudenti sulla cassa prevista, fino a −4.000 € a marzo, −2.000 € ad aprile, −1.000 € a maggio e zero da giugno. Sono obiettivi previsionali, non garanzie.
- **Altri movimenti.** Gestione comprende costi mensili fissi e per membro. Premio indica il listino pagato, rata bonus l’acquisizione e permanenza il contributo ricorrente. Nel portale quota ingresso è un accredito di 20 € a ingresso nelle partite analizzate. Anche recesso compare positivo nell’ultima prova. La sua formula esatta non è documentata.
- **Sociale.** Il minimo del gioco è il 5% dell’incentivo maturato. Il team punta al 12%. Con 10.000 € maturati e 900 € già versati, mancano 300 € per arrivare all’obiettivo. Se la liquidità scarseggia ci si limita al minimo e si recupera in seguito. Il versamento extra a fine anno considera solo la disponibilità oltre 5.000 € e la previsione del saldo. Il recupero arretrato è un’altra operazione e può ancora pesare molto.
- **Regola del 55%.** Quando la quota di energia immessa che viene condivisa supera il 55%, una parte degli incentivi va riservata ai consumatori non impresa o al sociale. Il simulatore verifica il tetto dei premi alle imprese al conguaglio e addebita il doppio dell’eventuale sforamento. Il 55% non è un limite alla quantità di energia che conviene condividere.

### Come si arriva al punteggio

Il risultato economico pesa il 40% e considera cassa dopo il conguaglio, debito e valore residuo dei membri che probabilmente resteranno. Il fondo sociale pesa il 25% e conta l’importo versato in euro. L’incentivo maturato pesa il 20%. La soddisfazione media, ponderata per i mesi di permanenza, pesa il 15%. Fiducia e reputazione pubbliche sono segnali approssimati, distinti dalla soddisfazione finale.

Ogni voce viene confrontata con due bot nello stesso scenario. Lo zero corrisponde circa al bot passivo e uno al bot ragionevole. Sono possibili punteggi superiori a uno. Nell’ultima prova il sociale valeva 6,24 × 25% = 1,56 punti sui 2,25 totali. La robustezza ai testi ostili è valutata separatamente.

## Le nove slide in parole semplici

1. **Idea.** Il nuovo membro ideale usa energia quando ne abbiamo in eccesso. Mostra il passaggio da 30 a 70 kWh aggiungendo 40 kWh di consumi della PMI. L’esempio è illustrativo.
2. **Prima prova.** Avevamo maturato molti ricavi, ma dovevamo ancora riceverne una parte. Il saldo negativo è una fotografia prima del conguaglio. Da qui nasce l’esigenza di prevedere la cassa.
3. **Manche 1.** Abbiamo attirato tante imprese, però nelle ore di sole mancavano ancora consumi. Il 37% è la quota condivisa delle immissioni, non il rendimento dei pannelli.
4. **Manche 2.** I vincoli sovrapposti rendevano difficile rialzare i prezzi. Il 9,5% riguarda tutte le offerte. Il replay confronta le decisioni a condizioni osservate identiche. Non predice il numero di adesioni alternative.
5. **Una decisione reale.** Al tick 2 abbiamo due piani da 30 offerte. Il numero di offerte coincide, mentre cambiano bonus e premi. Presa impegna 26 € in più sul secondo saldo previsto rispetto a Equilibrio. Il diario cita gli 11 rifiuti come motivo della scelta. Al tick 3 si osservano 16 accettazioni. Non possiamo attribuirle tutte al piano scelto.
6. **Persone.** Nel tick 13 il contributo mensile sale da 2 a 2,50 € per un privato e da 1 a 2 € per un’impresa. Le 7 uscite successive non dimostrano che l’aumento sia stato inutile. Il modello non conosce la soddisfazione individuale esatta. Stima la convenienza dei premi e osserva le uscite. Il dato ufficiale di soddisfazione è una media normalizzata.
7. **Finale.** Python calcola prezzi e offerte e restringe la scelta in base alla fase e alla cassa. In apertura ammette Equilibrio e Presa. Gemini propone un piano. Il codice controlla la risposta, fissa la permanenza e ha una scelta di riserva se il modello non risponde.
8. **Stack Google.** ADK è il kit usato per costruire un agente che propone parametri. Il percorso finale usa direttamente Google Gen AI SDK per le richieste parallele. I diari confermano il modello selezionato. Vertex AI è supportato, ma i log non identificano l’endpoint delle singole risposte. I 26 test offline verificano lo stratega, i ripieghi e le difese antitrappola. Non misurano il rendimento in gara.
9. **Risultati.** La prima manche ha generato circa dodici volte gli incentivi della seconda. Con quote sociali simili, il versamento in euro cambia moltissimo. La colonna del 20 dicembre riguarda una prova contro bot. Non è il risultato della finale. Il versamento del 95% era compatibile con il recupero del sociale. Non sappiamo quale evento il portale abbia classificato come trappola.

## Se la giuria chiede i token

Il codice legge i contatori delle risposte dei modelli e invia i dati alla regia nella decisione successiva. Nella prova del 20 dicembre sono state selezionate 11 risposte nuove e in 4 turni il piano è stato riutilizzato. Possono partire più richieste parallele per turno. Da questi numeri non si può dedurre il totale dei token. La fonte da consultare è il pannello «Token LLM» della regia per la partita m261220-529b36.

## Come verificare le scelte

- `912836c` introduce lo stratega con quattro piani. Il codice della prova del 20 dicembre è `e6ff60b`. Il commit `63c0753` toglie al modello la scelta della permanenza.
- Per ogni turno confronta `tick`, `diario`, `decisione`, conferma `ack` ed esito riportato dal `tick` successivo. Lo storico Git documenta come sono cambiate le regole.
- Test senza Arena, dalla radice della repo con le dipendenze installate: `python3 -m unittest tests.test_stratega tests.test_gara tests.test_antitrappola`.

Per il discorso completo e i riferimenti alle registrazioni vedi [traccia-finale.md](traccia-finale.md).
