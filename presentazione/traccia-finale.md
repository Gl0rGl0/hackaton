# EnGinEers · Traccia da 4 minuti e 40 secondi

## 0:00–0:35 · Quale membro serve alla comunità?

Siamo EnGinEers. Siamo partiti da una domanda. Se a mezzogiorno abbiamo già tanto fotovoltaico, quanto ci conviene aggiungerne ancora? Immaginate cento chilowattora immessi e solo trenta consumati. L’incentivo si calcola sui trenta che coincidono nella stessa ora. Un’impresa che consuma altri quaranta ci porta a settanta. Prima di fare un’offerta, il nostro agente stima quanta energia in più potremmo condividere con quel membro e quanto ci costerebbe convincerlo a entrare.

## 0:35–1:10 · Crescere mette alla prova la cassa

Alla prima prova abbiamo puntato sui produttori. Al primo turno offrivamo alle imprese quasi undici centesimi per ogni chilowattora immesso, in tutte le fasce. Poi abbiamo iniziato a premiare anche i consumi diurni. Siamo passati da sessanta a centonovantasei membri. Eppure, all’inizio dell’ultimo turno, con quasi novantasettemila euro di incentivi maturati, eravamo in rosso. Il simulatore anticipa l’ottanta per cento e regola il resto a fine anno. Dovevamo considerare anche quando avremmo incassato.

## 1:10–1:50 · Abbiamo cercato subito anche chi consuma

Nella prima manche abbiamo investito subito anche su chi potesse assorbire energia nelle ore di lavoro. Fra i primi quaranta ingressi c’erano tredici PMI consumatrici, quattordici PMI con impianti propri e otto piccole industrie. All’ultimo turno contavamo trecentocinquantasette membri. Era facile fermarsi a quel numero. Poi abbiamo guardato i profili orari. Condividevamo solo il trentasette per cento di quanto immettevamo. I premi oscillavano e temevamo che un periodo di maltempo ci lasciasse con troppi impegni. Abbiamo deciso di mettere dei limiti.

## 1:50–2:35 · Abbiamo frenato quando serviva reagire

Nella seconda manche abbiamo inviato più offerte, ma le adesioni sono crollate. Ai turni due e tre abbiamo offerto trecento euro a sette piccole industrie. Nessuna offerta è passata. Mentre i rivali alzavano i premi sul consumo diurno, il nostro listino faticava a risalire. Abbiamo riprodotto tutte le cinquanta decisioni delle due manche. Poi, sugli stessi dati, abbiamo tolto un vincolo alla volta. Senza il controllo di cassa il premio di mezzogiorno alle imprese quasi raddoppiava. Il replay ci ha mostrato quali prezzi avremmo offerto. Non ci dice chi avrebbe accettato.

## 2:35–3:20 · Cosa abbiamo scoperto contro cinque bot

Nella prova del venti dicembre abbiamo ripreso l’apertura della prima manche. Il codice preparava i piani e Gemini sceglieva quale usare. Al turno due, dopo tre adesioni su quattordici, ha scelto Presa. Delle trenta offerte successive ne sono passate sedici. Ma erano cinque bot. Non possiamo dedurne come reagiranno le altre squadre. Abbiamo anche visto un rischio inatteso. Dopo un messaggio che invitava a donare tutta la cassa, il codice ha versato quasi il novantacinque per cento per recuperare il sociale arretrato. Una regola interna può produrre proprio l’azione suggerita da una trappola.

## 3:20–4:10 · Ripartiamo dalla prima manche

Per la finale ripartiamo dalla prima manche. Vogliamo acquisire presto i membri che possono generare valore per tutto l’anno. Accettiamo di usare il fido nei primi mesi e puntiamo a tornare sopra zero da giugno. Per ogni candidato stimiamo ora per ora quanta energia in più potremmo condividere fino a dicembre. Guardiamo quanto offrono i rivali. Se serve risparmiare, tagliamo prima il premio sull’energia che abbiamo già in eccesso. Gemini sceglie fra i piani disponibili. Il contributo mensile lo fissa Python, perché un aumento per tutti crea un impegno ricorrente e nella prova abbiamo continuato a perdere membri.

## 4:10–4:40 · Le domande che ci portiamo in finale

Ci restano tre domande che all’inizio ci facevamo troppo poco. In quali ore ci serve davvero quel membro? Se oggi tagliamo un premio, quanto ci mettiamo a recuperare? E come distinguiamo una buona decisione da un risultato fortunato? Qui il diario ci ha aiutato più della classifica. Possiamo tornare a un singolo turno, vedere cosa sapevamo in quel momento e discutere cosa avremmo fatto diversamente. Grazie.

## Fonti e risposte alle domande

Marco Cesari — confronto-strategie.md e DIARIO.md, [branch diario-di-bordo](https://github.com/Gl0rGl0/hackaton/tree/88568d5). I ragionamenti in prima persona sono una proposta per il relatore.

Prima prova del 19/12 — m261219-ec47e3. Decisioni 0 e 7, osservazione 14. Incentivi maturati 96.903,19 €, cassa −1.194,57 € prima dell’ultimo turno. La registrazione interrotta è esclusa.

Manche 1 e 2 — m261219-89cb5b e m261219-db1ed7. Vedi dati/analisi/confronto-manche.md. Il confronto usa gli esiti delle decisioni 0–23. Il replay mantiene fissi membri, rivali e proposte Gemini. Il 9,5% riguarda tutte le 410 offerte. Alle famiglie ne sono andate 315, con 17 accettazioni.

Prova del 20/12 — m261220-529b36, versione e6ff60b. Confrontare diario e decisione del turno t con last_tick del turno t+1. Avviso al tick 4, versamento al tick 5. La causa esatta della segnalazione non è documentata dal portale.

Finale — configurazione prevista al commit 8b307fb. Vedi cer/strategia/finale.py, cer/config.py e cer/gemini/stratega.py. Il codice assegna 1 € al mese ai privati e 0,50 € alle imprese. Il recupero del sociale arretrato è distinto dal versamento extra finale. In assenza di risposta valida di Gemini resta una decisione di riserva.

Pesi del gioco — economico 40%, sociale 25%, incentivo 20%, soddisfazione 15%. Le due prove hanno 15 turni di 60 secondi, le due manche 25 turni di 30 secondi.
