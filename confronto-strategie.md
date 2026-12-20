# Le tre strategie a confronto: manche 1, manche 2, finale

Confronto a grandi linee fra le tre versioni del codice: quale era più aggressiva e quale più "intelligente".
Fonti: la mappa del codice (`STRUTTURA.md`), gli interruttori in `cer/config.py`, i messaggi dei commit e il
confronto rigiocato di Daniel in [confronto-manche.md](https://github.com/Gl0rGl0/hackaton/blob/main/dati/analisi/confronto-manche.md). Non è una rilettura riga per riga.

- **Manche 1**: codice del tag `manche-1`, tutti gli interruttori `USA_*` spenti (oggi `STRATEGIA=manche1`).
- **Manche 2**: commit `b642a9f`, tutti gli interruttori `USA_*` accesi.
- **Finale**: `STRATEGIA=finale` su `main` (ultimo commit `8b307fb`, 20/12).

## Manche 1: aggressiva e semplice

Il listino seguiva quanto vale un kWh condiviso, con un minimo di attenzione a non perdere membri. Le offerte
avevano un budget e sceglievano i candidati che rendevano di più. Il sociale si versava a rate e Gemini spostava
pochi parametri.

- **Aggressiva sui prezzi**: premi alle imprese intorno a 5 centesimi/kWh. Su 383 offerte ne hanno accettate 199
  (52%), e siamo passati da 60 a 357 membri.
- **Poco intelligente**: non prevedeva la cassa, non guardava i rivali, non ragionava ora per ora. Ha preso
  troppi produttori e pochi consumi di giorno, quindi solo il 37% dell'energia immessa era condivisa.
- **Prudente sul debito senza volerlo**: non è mai andata in rosso (minimo 575 € in cassa).
- **Risultato**: prima su 9 con 3,79 punti.

## Manche 2: intelligente nei pezzi, timida nell'insieme

La manche 1 con tutte le aggiunte accese: previsione della cassa con un semaforo di crisi, limiti di variazione
del listino, offerte calcolate sul valore futuro, lettura dello storico e dei segnali, riconoscimento del
maltempo, difese dalle trappole.

- **Ogni regola da sola aveva senso, insieme hanno bloccato tutto**: il tetto di cassa ha ridotto la spesa in 20
  turni su 24. I premi potevano solo scendere: alle famiglie arrivavano quasi a zero, e il 96% dei premi è finito
  alle imprese.
- **Offerte sbagliate**: 315 offerte su 410 sono andate alle famiglie e ne hanno accettate solo il 9,5%. In
  apertura le piccole industrie non le abbiamo prese, mentre nella manche 1 erano state 8.
- **Gemini quasi inutile**: spostava la spesa dello 0,1%, e la permanenza che chiedeva veniva tagliata a 0,50 €
  senza dirlo.
- **Risultato**: sesta su 9 con 0,25 punti, da 60 a 57 membri. Era la più "intelligente" e la meno aggressiva, ed
  è andata peggio.

## Finale: aggressiva come la manche 1, con pochi pezzi intelligenti mirati

Riparte dalla manche 1 e aggiunge solo quello che serve a usare meglio lo slancio.

- **Più aggressiva delle altre due sul debito**: va in rosso di proposito nei primi mesi (fino a −4.000 € a
  marzo, −1.000 € a maggio, da giugno mai sotto zero) per prendere membri finché costano poco. Al primo turno fa
  24-30 offerte invece di 5-8.
- **Intelligente dove serviva**:
  - il listino guarda la CER rivale che paga meglio e può salire, non solo scendere;
  - le offerte stimano ora per ora quanta energia condivisa porta ogni candidato fino a fine anno, quindi
    entrano anche i consumatori di giorno;
  - se la cassa si avvicina al limite, si tagliano prima i premi sull'energia in eccesso.
- **Gemini con meno potere ma usato davvero**: sceglie fra piani che il codice ha già verificato, e in apertura
  solo fra quelli aggressivi. La permanenza la decide il codice.
- **Sociale**: 12% dell'incentivo man mano; nei mesi in rosso solo il minimo, poi recupero dell'arretrato.
  All'ultimo turno si aggiunge solo la cassa sopra i 5.000 €.
- **Rischi**: è la più complessa e non è ancora stata giocata contro le altre squadre. L'unica prova, contro 5
  bot, non dice quanto vale. Ha mostrato però un punto debole: il recupero del sociale arretrato ha versato il
  95% della cassa subito dopo un avviso-trappola, e con il codice attuale può ancora succedere.

## In una riga

| | Aggressività | Intelligenza | Risultato |
|---|---|---|---|
| Manche 1 | alta sui prezzi, nessun debito | bassa | 1ª su 9 |
| Manche 2 | bassa, vincoli che si sommano | alta nei pezzi, incoerente nell'insieme | 6ª su 9 |
| Finale | la più alta (debito voluto all'inizio) | alta, ma su pochi punti mirati | non ancora giocata; prova solo contro bot |

La lezione della manche 2 è che l'intelligenza aggiunta come una serie di freni ci ha tolto l'aggressività che ci
aveva fatto vincere. La finale prova a usarla per spingere meglio invece che per frenare: è un'intenzione, non
ancora un risultato.
