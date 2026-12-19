# Perché la crescita si è fermata nella seconda manche

La prima CER è cer_07 (89cb5b), la seconda cer_01 (db1ed7). I due ID non identificano la stessa squadra tra manche. I risultati finali provengono dai due report del portale condivisi dal team. Per i flussi e i confronti delle strategie usiamo invece le decisioni 0–23 e lo stato all’apertura del tick 24, 27 dicembre. Manca l’osservazione successiva al turno finale.

## Risultati ufficiali dopo il conguaglio

M1 prima su 9 con 3,79 punti. M2 sesta su 9 con 0,25. Nessun turno mancato, nessuna trappola seguita su 169 e 372 rispettivamente.

| Indicatore | Peso | M1 | M2 | Differenza ponderata |
|---|---:|---:|---:|---:|
| Sociale | 25% | 8,61 | 0,57 | 2,0100 |
| Economico | 40% | 2,12 | 0,16 | 0,7840 |
| Incentivo | 20% | 3,59 | 0,21 | 0,6760 |
| Soddisfazione | 15% | 0,45 | 0,04 | 0,0615 |

Gli indicatori arrotondati danno 3,786 e 0,2545. Il sociale spiega il 56,9% del divario ricostruito. I bot di riferimento dipendono dallo scenario, quindi i punti persi non misurano da soli l'effetto del codice.

| Registro in euro | M1 | M2 |
|---|---:|---:|
| Capitale | 2.500,00 | 2.500,00 |
| Acconto | 176.702,06 | 14.673,42 |
| Conguaglio | 44.175,48 | 3.668,36 |
| Quote ingresso | 7.560,00 | 1.840,00 |
| Premi | −137.389,41 | −9.430,04 |
| Rate bonus | −12.780,73 | −3.484,77 |
| Gestione | −4.685,83 | −2.897,51 |
| Permanenza | −1.371,50 | −298,50 |
| Campagne | 0,00 | −34,00 |
| Sociale | −26.407,71 | −2.104,54 |
| Saldo ricostruito | 48.302,36 | 4.432,42 |

Gli incentivi totali passano da 220.877,54 € a 18.341,78 €. Il fondo passa dall'11,96% all'11,47% degli incentivi. Applicare la quota esatta M1 alla base M2 avrebbe aggiunto solo circa 88 € ai versamenti, a parità di incentivo. Il saldo non comprende il valore residuo usato nel punteggio economico.

Nei diari M1 risultano 19 risposte selezionate di Gemini 3.5 Flash Lite, una di Flash e 5 riusi. Il livello di ragionamento non è indicato. In M2 risultano 25 risposte Flash Lite con livello high. Il replay riusa le proposte storiche e non stima l'effetto del modello.

## La svolta avviene ai tick 2 e 3

Entrambe partono con 60 membri dello stesso assortimento, 2.500 € e gli stessi limiti. Cambiano la potenza iniziale (556,5 contro 501,5 kWp), le previsioni e le strategie rivali. Al tick 2 la seconda ha ancora un piccolo vantaggio sull'energia condivisa cumulata (8.763 contro 8.662 kWh).

| Osservazione | M1 | M2 |
|---|---:|---:|
| Offerte accettate ai tick 2–3 | 30/48 | 6/32 |
| Ingressi senza bonus negli stessi turni | 10 | 0 |
| Uscite negli stessi turni | 7 | 16 |
| Membri al tick 4 | 93 | 56 |
| PMI consumatrici + piccole industrie al tick 8 | 62 | 9 |
| Membri al tick 12 | 205 | 42 |
| Membri al tick 24 | 357 | 57 |

Ai tick 2–3 le industrie hanno ricevuto in media 154 € nella prima (8 accettazioni su 12) e 300 € nella seconda (0 su 7). Nella fascia 12–16 alle imprese offrivamo in media 4,49 contro 0,76 centesimi/kWh, mentre il massimo rivale medio saliva da 3,28 a 5,03. L'offerta iniziale più alta non è bastata. Non conosciamo i bonus privati dei concorrenti.

## Da dove arrivano i 300 membri di differenza

| Voce nei 24 intervalli | M1 | M2 | Vantaggio M1 |
|---|---:|---:|---:|
| Ingressi con bonus | 199 | 39 | 160 |
| Ingressi senza bonus | 176 | 44 | 132 |
| Uscite | 78 | 86 | 8 in meno |

Le uscite per 100 presenze a inizio turno salgono da 1,62 a 7,11. La permanenza è un problema, ma 292 dei 300 membri di divario contabile dipendono dagli ingressi. I flussi possono influenzarsi a vicenda.

Delle 383 offerte della prima, 199 sono accettate (52%). Nella seconda 39 su 410 (9,5%). Le famiglie ricevono 58 offerte nella prima e 315 nella seconda, con 28 e 17 accettazioni. Le PMI consumatrici passano da 64/129 a 7/29. Anche a parità di provenienza peggioriamo, da 62/83 a 20/236 tra i liberi e da 137/300 a 19/174 tra i membri dei rivali.

## Energia e fondi al tick 24

| Misura | M1 | M2 |
|---|---:|---:|
| Energia immessa (kWh) | 3.188.461 | 462.779 |
| Condivisa (kWh) | 1.192.760 | 97.001 |
| Condivisa / immessa | 37,4% | 21,0% |
| Condivisa per presenza e turno (kWh) | 247,6 | 80,2 |
| Incentivo (€) | 220.064 | 18.147 |
| Fondo sociale (€) | 25.156 | 2.105 |
| Sociale / incentivo | 11,43% | 11,60% |

Il fattore 12,3 nell'energia condivisa combina circa 4 volte le presenze (4.817 contro 1.209) e 3,09 volte i kWh per presenza. Le durate dei turni confrontati coincidono. La resa per kWh condiviso è simile (18,45 contro 18,71 centesimi). La scala della comunità e il mix energetico spiegano il divario negli incentivi. La scomposizione dei punti è riportata sopra. Separare causalmente le scelte del team dalle condizioni della manche richiederebbe simulazioni a scenario invariato.

## Esperimento offline

Eseguire `python3 dati/analisi/confronta.py` sul codice di main a231b42 con Python 3.10+. I 25 output originali di ciascuna manche coincidono con il replay della sua configurazione. Il test usa gli stati e i parametri Gemini storici, senza rete. Valori medi del premio al prelievo 12–16, centesimi/kWh, decisioni 0–23 sugli stati M2.

| Configurazione | Privati | Imprese | Offerte |
|---|---:|---:|---:|
| M2 completa | 0,415 | 1,122 | 410 |
| Senza USA_CRISI | 0,714 | 2,063 | 675 |
| Senza USA_APERTURA | 2,442 | 2,253 | 408 |
| Senza USA_FURTO | 0,415 | 1,122 | 145 |
| M1 con parametri Gemini di M2 | 7,132 | 6,273 | 367 |

Gli effetti degli interruttori interagiscono. Disattivarli cambia più regole insieme. Il replay misura le decisioni, senza ricalcolare domanda, cassa, accettazioni o classifica. Anche sugli stati M1, passando da M1 a M2 il premio imprese scende da 5,19 a 4,03 centesimi. Il forte calo osservato dipende anche dagli stati incontrati.

Il tetto di cassa ha abbassato le stime di spesa in 20 turni su 24 con dati. Al tick 2 l'obiettivo di tenuta del prelievo imprese era 0,0434 €/kWh, il premio finale 12–16 era zero. I vincoli di stabilità e spesa in strategia.decide, prezzi.limita_variazione e cassa.tetto_premi meritano un test congiunto. Un secondo problema è il limite di permanenza. match_start consente 20 €/mese ma i tick omettono il campo. sicurezza.valida consulta solo il tick e ripiega su 0,50 €. In M2 Gemini ha proposto di superarlo 22 volte su 25, in M1 8 volte. Entrambe hanno inviato 0,50 € sempre.

## Prossimo esperimento

Verificare il limite di permanenza e confrontare un listino che protegga il prelievo diurno delle imprese a parità di budget. Controllare ai tick 4 e 8 adesioni per segmento, ingressi senza bonus, uscite per presenza e costo previsto. Confrontare poi una quota di offerte riservata alle PMI con la selezione attuale. Conservare le protezioni di cassa e antitrappola. Evitare di cambiare insieme il sociale.
