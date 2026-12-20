# What-if: strategia aggressiva sulle registrazioni (20/12/2026, dopo la challenge)

Calcolato con `strumenti/what_if.py` (branch `what-if`), nessuna chiamata all'arena. Ogni partita è rigiocata
con un modello di ingressi e uscite tarato sulle altre otto registrazioni; "giocata (modello)" è lo stesso modello
sulle decisioni giocate, da confrontare con "vera" per l'errore del modello.

## Totali sulle nove registrazioni

| Strategia | Membri a fine partita | Incentivo maturato | Cassa minima peggiore | Partite con cassa minima sotto −2.000 € |
| --- | ---: | ---: | ---: | ---: |
| giocata (modello) | 1.450 | 729.811 € | −5.857 € | 1 |
| manche 1 (codice del tag) | 1.687 | 870.778 € | −27.745 € | 5 |
| finale | 1.807 | 783.119 € | −22.796 € | 3 |
| **aggressiva** | **1.995** | **940.563 €** | −16.317 € | 1 |

La cassa minima peggiore è sempre quella della manche 1 rigiocata (m261219-89cb5b): lì il modello sottostima
l'incentivo vero (133.000 € contro 220.000 €) e la cassa ne esce più bassa per tutte le strategie.

## Manche finale (m261220-daae3b, cer_07)

| | Membri fine | Ingressi | Uscite | Incentivo | Bonus | Cassa minima | Cassa fine |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| vera | 85 | 78 | 53 | 50.144 € | | 313 € | 1.585 € |
| giocata (modello) | 111 | 164 | 113 | 63.363 € | 6.768 € | 1.944 € | 6.664 € |
| manche 1 | 121 | 193 | 133 | 97.993 € | 7.755 € | 2.033 € | 7.396 € |
| aggressiva | 147 | 242 | 155 | 81.433 € | 16.447 € | 2.353 € | 15.948 € |

Sulla finale il codice della manche 1 fa più incentivo dell'aggressiva (paga di più col listino), ma sulle altre
partite porta la cassa a −10.000/−28.000 €; l'aggressiva resta sopra lo zero.

## Errore del modello (giocata modello contro vera)

Membri a fine partita: manche 1 247 contro 357, finale 111 contro 85, cer_05 125 contro 148, manche 2 95 contro
57. Il modello tende alla media: sottostima le partite andate bene e sovrastima quelle andate male. Le differenze
fra strategie sulla stessa partita sono più affidabili dei livelli.

## Limiti

- I rivali giocano come nella registrazione, non reagiscono.
- Le decisioni si prendono sulle osservazioni vere (coi membri veri), non con la popolazione attesa.
- I kWh dei candidati vengono dalle loro dichiarazioni scontate; la condivisa è tarata per fascia sul periodo vero.

## Varianti provate (incentivo e cassa nel what-if)

- Togliere l'eccesso di listino ai segmenti già ben tenuti: peggio (meno ingressi spontanei di aziende).
- Pareggio con l'85% dell'incentivo atteso più un quarto della cassa: peggio di 0,5 e niente cassa, in incentivo
  e in cassa minima su 8 partite su 9 (i soldi rendono di più in bonus).
- θ 1,3 sui membri, rientro senza riserva, bonus 290 € a tutte le aziende: peggio.
