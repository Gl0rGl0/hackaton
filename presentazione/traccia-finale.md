# EnGinEers · Pitch per la giuria

## 0:00–0:30 · La strategia

Siamo EnGinEers. A mezzogiorno la nostra comunità immette cento chilowattora e ne consuma trenta. Quanto vale un altro pannello in quell’ora? Poco. Invece un’impresa che consuma altri quaranta chilowattora porta l’energia condivisa da trenta a settanta. È su quella parte che riceviamo l’incentivo. Il nostro agente sceglie chi invitare e quali consumi premiare, cercando di mantenere le promesse fatte ai membri.

## 0:30–0:50 · Prima prova

Nella prima prova siamo cresciuti fino a centonovantasei membri. Avevamo maturato quasi novantasettemila euro di incentivi, eppure all’inizio dell’ultimo turno eravamo in rosso. Il venti per cento arriva a fine anno. Dovevamo prevedere anche quando avremmo potuto pagare le persone.

## 0:50–1:15 · Manche 1

Nella prima manche abbiamo cercato presto aziende e consumatori diurni. Trentacinque dei primi quaranta ingressi erano PMI o piccole industrie. All’ultimo turno eravamo in trecentocinquantasette, ma condividevamo appena il trentasette per cento dell’energia immessa. I premi oscillavano. Temendo che il maltempo riducesse gli incassi, abbiamo deciso di limitare spesa e aumenti.

## 1:15–1:50 · Manche 2

Alla seconda manche abbiamo fatto più offerte. Le accettazioni sono passate dal cinquantadue a meno del dieci per cento. Avevamo sommato due regole prudenti e il nostro listino faticava a risalire. Abbiamo rigiocato le decisioni salvate cambiando una regola alla volta. Senza il tetto di cassa il premio alle imprese a mezzogiorno quasi raddoppiava. Il replay misura i prezzi che avremmo offerto. Non ci dice quali clienti ci avrebbero scelto.

## 1:50–2:30 · Una decisione reale

Guardiamo il turno due della prova contro cinque bot. Avevamo ricevuto undici rifiuti su quattordici offerte. Python ha preparato due piani da trenta offerte ciascuno. Con Equilibrio il secondo saldo previsto era meno duecentottantadue euro. Con Presa, meno trecentootto. Gemini ha scelto Presa per rendere più competitivi i bonus dopo i rifiuti. Il codice ha verificato la decisione, l’Arena l’ha accettata e al turno successivo abbiamo contato sedici adesioni su trenta. Era una prova contro bot. Non sappiamo quante ne avrebbe ottenute Equilibrio.

## 2:30–3:00 · Le persone

Chi è già con noi guarda quanto riceve nel tempo. Confrontiamo i premi dei rivali sui consumi dei nostri membri e osserviamo le uscite. Nella prova abbiamo anche alzato il contributo mensile per tutti. Sono usciti comunque sette membri. Non sappiamo quanti ne abbiamo trattenuti. Con una soddisfazione di zero virgola ventitré, migliorare la permanenza resta un problema aperto. Per la finale abbiamo lasciato al codice la responsabilità di quella spesa.

## 3:00–3:30 · La configurazione finale

Ripartiamo dalla prima manche. Investiamo presto e stimiamo, ora per ora, quanta energia in più porterà ogni candidato fino a dicembre. Usiamo il fido con una soglia che torna a zero da giugno. In apertura ammettiamo solo i piani di crescita. Più avanti possiamo difendere chi è con noi o ridurre la spesa. Al sociale puntiamo a destinare il dodici per cento degli incentivi.

## 3:30–4:05 · Lo stack Google

Abbiamo sviluppato un agente con Google ADK per proporre parametri strutturati. Per la finale ci serviva una scelta fra piani già verificati. Usiamo direttamente il Google Gen AI SDK, che ci permette di interrogare più modelli in parallelo e gestire le scadenze. Nella prova del venti dicembre abbiamo selezionato undici risposte di Gemini Flash Lite e riusato il piano quattro volte. Se Gemini non risponde, Python ha una decisione di riserva. Il diario conserva la decisione e Git documenta le modifiche successive.

## 4:05–4:40 · Risultati e conclusioni

Nell’ultima prova abbiamo incassato circa novantacinquemila euro di incentivi, versato quasi tredicimila euro al sociale e chiuso con oltre ventimila euro in cassa. I contatori dei token vanno alla regia. Guardate invece le due manche. Abbiamo destinato al sociale circa il dodici per cento in entrambe, ma nella prima abbiamo potuto versare oltre dodici volte tanto. La lezione che ci portiamo in finale è che anche una buona regola va verificata insieme alle altre. Grazie.

## Fonti e risposte alle domande

- **Strategia e persone.** La prima slide è un esempio. Le altre usano i report del team e i file in registrazioni/. La prima prova è m261219-ec47e3. I valori sono all’apertura dell’ultimo turno, prima del conguaglio.
- **Manche.** m261219-89cb5b e m261219-db1ed7. Il replay ha riprodotto le 50 decisioni. Per le offerte usiamo i primi 24 turni di ciascuna gara, con esito nell’osservazione successiva. Vedi dati/analisi/confronto-manche.md e il confronto di Marco nel commit 88568d5 del diario.
- **Decisione reale.** m261220-529b36, versione e6ff60b. Confrontare tick_002, diario_002, decisione_002, ack_002 e tick_003. I saldi sono stime di cassa. Le 16 adesioni alle offerte sono distinte dai 17 ingressi totali. Le cifre sulla permanenza sono in decisione_013 e tick_014.
- **La trappola.** L’avviso compare nel tick 4. Il versamento del turno 5 è di 1.486,30 € su 1.567,42 € disponibili. Il portale conta una trappola senza identificarne l’origine. Il recupero del fondo arretrato può produrre quell’azione anche da solo.
- **Stack Google.** cer/gemini/agente_adk.py e consulta.py contengono Agent e InMemoryRunner per i parametri. Per la scelta del piano stratega.py richiede candidati configurati e passa da gara.py al Google Gen AI SDK. Il client supporta Vertex AI e Gemini API. I diari non permettono di certificare quale endpoint abbia servito ogni risposta. La modalità high è registrata nelle undici risposte selezionate il 20 dicembre.
- **Consumi.** Il codice legge usage_metadata e invia input e output tramite ArenaClient.add_usage, includendo i token di ragionamento nel percorso parallelo se disponibili. Il totale ufficiale è nel pannello Token LLM della regia. I riusi e le risposte selezionate non equivalgono alle chiamate totali, perché possono partire più richieste in parallelo.
- **Risultati.** Totale degli incentivi = acconto + conguaglio. Cassa ricostruita sommando tutte le voci dei registri ufficiali, capitale incluso. Il punteggio economico comprende anche debito e valore residuo. I quattro indicatori sono normalizzati rispetto ai bot di riferimento. Per la prova del 20/12 i punteggi sono economia 0,57, sociale 6,24, incentivo 2,15, soddisfazione 0,23.
