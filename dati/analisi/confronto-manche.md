# Perché la crescita si è fermata nella seconda manche

La prima CER è cer_07 (89cb5b), la seconda cer_01 (db1ed7). I due ID non identificano la stessa squadra tra manche. Per entrambe confrontiamo le decisioni 0–23 e lo stato all'apertura del tick 24, 27 dicembre. L'ultimo turno e il conguaglio restano esclusi. Il primo posto della prima manche è riferito dal team, manca il report finale. Nella seconda il report indica 6° su 9, 0,25.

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

Il fattore 12,3 nell'energia condivisa combina circa 4 volte le presenze (4.817 contro 1.209) e 3,09 volte i kWh per presenza. Le durate dei turni confrontati coincidono. La resa per kWh condiviso è simile (18,45 contro 18,71 centesimi). La scala della comunità e il mix energetico spiegano il divario negli incentivi. Non possiamo attribuire a ogni fattore punti di classifica senza il primo report e i bot di riferimento.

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
