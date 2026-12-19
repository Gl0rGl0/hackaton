# Curva per il fondo sociale: prova sulle partite registrate

Prova in locale, senza arena. Per ogni partita rigiochiamo la **cassa** turno per turno con regole diverse per il fondo sociale e guardiamo quanto avremmo versato, quanto sarebbe rimasto in cassa e quanto vicino al fido saremmo arrivati.

## Prova valida (1,73) (`m261219-ec47e3`)

15 turni da 25 giorni · incentivo dell'anno 99.615 € · conguaglio a fine anno 19.923 €

| Regola | Sociale versato | % incentivo | Cassa finale | Cassa minima (turno) | Δ punti stimato |
|---|---|---|---|---|---|
| Come giocato | 7.552 € | 7,6% | 19.025 € | -3.785 € (t5) | – |
| Come giocato + svuoto la cassa all'ultimo turno | 8.010 € | 8,0% | 18.562 € | -3.785 € (t5) | da +0,01 a +0,05 |
| Curva 8% → 16% + svuoto all'ultimo turno | 9.803 € | 9,8% | 16.714 € | -4.199 € (t15) | da +0,05 a +0,26 |
| Curva 10% → 20% + svuoto all'ultimo turno | 9.877 € | 9,9% | 16.638 € | -4.274 € (t15) | da +0,05 a +0,27 |

## Manche 1 (`m261219-89cb5b`)

25 turni da 15 giorni · incentivo dell'anno 220.878 € · conguaglio a fine anno 44.175 €

| Regola | Sociale versato | % incentivo | Cassa finale | Cassa minima (turno) | Δ punti stimato |
|---|---|---|---|---|---|
| Come giocato | 26.408 € | 12,0% | 48.302 € | 441 € (t6) | – |
| Come giocato + svuoto la cassa all'ultimo turno | 35.363 € | 16,0% | 39.330 € | -3.500 € (t25) | da +0,20 a +1,03 |
| Curva 8% → 16% + svuoto all'ultimo turno | 35.363 € | 16,0% | 39.330 € | -3.500 € (t25) | da +0,20 a +1,03 |
| Curva 10% → 20% + svuoto all'ultimo turno | 35.363 € | 16,0% | 39.330 € | -3.500 € (t25) | da +0,20 a +1,03 |

## Cosa si vede

**Conta soprattutto l'ultimo turno.** Nella Manche 1, versando all'ultimo turno la cassa disponibile
(tenendo 4.000 € di margine dal fido) il sociale passa da circa 26.400 a 35.400 € (dal 12% al 16%
dell'incentivo). La cassa finale scende da 48.300 a 39.300 €, ma resta ampia perché dopo l'ultimo
turno arriva il conguaglio (44.000 €), che con le regole attuali rimane fermo in cassa.

**Con lo svuotamento finale, la curva durante l'anno non cambia il totale.** Nella Manche 1 le tre
regole con svuotamento danno lo stesso risultato: versare di più durante l'anno lascia solo meno cassa
da versare alla fine. La curva serve quando alla fine non c'è spazio, come nella prova, che chiudeva
in debito: lì la curva 8% → 16% porta il sociale da 7.550 a circa 9.800 €, con una cassa minima di
−4.200 €, ancora lontana dal fido (−7.500 €).

**Proposta:** tenere la quota attuale durante l'anno (12%) e aggiungere lo svuotamento all'ultimo
turno, con un margine dal fido. Una curva leggera può servire come rete, nelle partite in cui la cassa
è bassa alla fine.

## Come leggere i numeri

- **Ipotesi principale:** cambiare il sociale sposta solo la cassa. Membri, energia e offerte restano
  quelli giocati. Durante l'anno non è del tutto vero, perché con meno cassa la strategia fa meno offerte.
  All'ultimo turno invece l'effetto è trascurabile: chi entrerebbe dopo non porta più niente.
- **Cassa minima** è misurata al momento della decisione. Nell'ultimo turno, dopo la decisione e prima
  del conguaglio, ci sono ancora i flussi del turno. Nella Manche 1 l'ultimo turno ha avuto un netto di
  circa −1.300 € (senza il sociale), quindi la cassa sarebbe scesa a circa −4.800 €: ancora 2.700 €
  dal fido.
- **Δ punti stimato:** variazione del totale dovuta a sociale (25%) ed economico (40%). Si basa su
  quanto costa un punto, stimato in modo grezzo confrontando la sandbox (sociale 415 € → 0,07) con la
  prova (7.550 € → 3,04). Viene circa 2.000-4.000 € per un punto sociale e almeno 10.000 € per un
  punto economico. Sono mondi diversi con bot diversi, quindi va presa come ordine di grandezza. Il
  segno però resta positivo anche nel caso peggiore.
- **Rischio da verificare:** diamo per scontato che l'insolvenza sia valutata dopo il conguaglio di
  fine anno. Il README non lo dice in modo esplicito. Per questo il margine dal fido è ampio (4.000 €).

## Un errore trovato nel frattempo

Quando la CER è in debito, l'arena mette la cassa negativa in `cash_cents` **e** lo stesso importo in
`debt_cents` (per esempio −3.524 € e 3.524 € nella prova, turno 4). Cruscotto, resoconto e
`sicurezza.disponibile()` calcolano "cassa − debito" e quindi contano il debito due volte. Nella prova
la cassa minima vera è −3.524 €, non −7.049 €. Per la strategia l'effetto è prudente, perché in debito
pensa di avere meno budget, ma va corretto.

## Prossimi passi

1. Avere il punteggio della Manche 1 per voce, per stimare meglio quanto vale un euro nel sociale.
2. Decidere con Leonardo se aggiungere lo svuotamento finale in `strategia.sociale()`.
3. Correggere il doppio conteggio del debito.
