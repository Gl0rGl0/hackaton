# Apprendimento dalle partite registrate

`apprendimento.py` stima dai dati registrati due cose che oggi in `strategia.py` sono **costanti fisse
tarate a mano** sulla prova del 19/12:

| Costante in `strategia.py` | Valore oggi | Cosa rappresenta |
|---|---|---|
| `P_ACCETTA_LIBERO` | 0,35 | probabilità base che un candidato libero accetti un'offerta |
| `P_ACCETTA_ALTRA_CER` | 0,08 | la stessa, per chi è già in un'altra CER |
| `SCONTO_DICHIARAZIONI` | 0,8 | rapporto vero / dichiarato per kWp e consumi dei candidati |

Sono i numeri su cui si basa la scelta delle offerte ("zaino"). Se sono sbagliati, offriamo bonus alle
persone sbagliate o sopravvalutiamo l'energia che porterebbero.

**Stato:** il modulo è pronto e provato, ma **non è ancora collegato alla strategia**. Sotto c'è la
proposta di come collegarlo.

## Come si usa

```
.venv/bin/python apprendimento.py              # legge tutte le manche in registrazioni/
.venv/bin/python apprendimento.py <cartella>   # altre registrazioni
.venv/bin/python test_apprendimento.py         # prova automatica con verità nota
```

Da codice:

```python
import apprendimento
apprendimento.stima()      # tutti i dettagli (per tipo, per bonus, esempi)
apprendimento.costanti()   # {"P_ACCETTA_LIBERO": ..., "P_ACCETTA_ALTRA_CER": ..., "SCONTO_DICHIARAZIONI": ...}
```

`costanti()` non solleva mai eccezioni: se mancano i dati o qualcosa va storto restituisce i valori attuali,
e i risultati sono sempre dentro intervalli sicuri (`INTERVALLI`).

## Come funziona

Legge i file che `agente.py` salva a ogni turno in `registrazioni/<manche>/`: `tick_XXX.json`
(osservazione) e `decisione_XXX.json` (decisione inviata). Usa **solo numeri e id**, mai i testi
liberi `nota`, `avvisi` e `motivo`.

### 1. Probabilità che un'offerta venga accettata

- Per ogni offerta del turno *t* guarda l'osservazione del turno *t+1*. L'offerta è **accettata** se il
  candidato compare tra i membri nuovi o in `last_tick.entrati`.
- Divide i candidati in **liberi** e **già in un'altra CER** (`cer_attuale`), come fa la strategia.
- **Toglie l'effetto del bonus.** La strategia calcola `p = base × (1 + bonus/300)`. Il tasso grezzo di
  accettazione, quindi, non è confrontabile con la costante `base`. La stima usa
  `base = accettate / Σ(1 + bonus/300)`. Nella prova sintetica il tasso grezzo era 54%, la base
  stimata 47% e la verità 45%.
- Le offerte dell'ultimo turno registrato non hanno ancora un esito e vengono contate a parte.

### 2. Quanto i candidati gonfiano i dati

Quando un candidato diventa membro, confronta quanto aveva dichiarato con quanto si vede davvero:

- **kWp:** dichiarato come candidato contro il `kwp` registrato come membro;
- **consumo:** dichiarato contro quello **misurato** dalle serie orarie, pulite con `analisi.profilo_membro`.
  Si usano solo i **consumatori puri**, perché per i prosumer il prelievo è già al netto dell'autoconsumo.
  Si **salta la prima serie dopo l'ingresso**, che copre solo una parte del turno, e si prende la mediana
  delle serie successive.

### 3. Mescolare dati e valore attuale

Con pochi dati la stima resta vicina al valore attuale, con tanti dati segue i dati:

- offerte: `(accettate + attuale × 10) / (Σ fattori bonus + 10)`. Il valore attuale "vale" 10 offerte;
- dichiarazioni: media pesata tra la mediana dei dati e il valore attuale, che "vale" 5 coppie.

In `strategia.py` kWp e consumi usano lo stesso sconto, quindi `costanti()` combina le due stime
pesandole per numero di coppie.

## Verifica

`test_apprendimento.py` genera 3 manche sintetiche con valori veri noti, compreso l'effetto del bonus
sulle accettazioni e le serie parziali dei nuovi membri, e controlla che le stime li ritrovino:

| Cosa | Verità | Stima dai dati |
|---|---|---|
| Accettazione base, liberi | 45% | 47% |
| Accettazione base, altra CER | 10% | 8% |
| kWp vero / dichiarato | 0,70 | 0,70 |
| Consumo vero / dichiarato | 0,80 | 0,80 |

Il test controlla anche che i valori di partenza in `apprendimento.ATTUALI` coincidano con le costanti di
`strategia.py`: se qualcuno le cambia in un file solo, il test fallisce. Ho provato anche su dati sporchi e
su una cartella vuota: nessun errore.

## Code review

### Problemi trovati nella prima versione, già corretti

1. **Probabilità non confrontabile con la costante.** Il tasso grezzo includeva l'effetto del bonus,
   mentre `P_ACCETTA_*` è la probabilità base. Ora si divide per `Σ(1 + bonus/300)`.
2. **Consumo sottostimato per i nuovi membri.** Si usava la prima serie dopo l'ingresso, che è parziale.
   Ora si salta, e si usa la mediana delle serie successive.
3. **Rischio di import circolare.** Il modulo importava le costanti da `strategia.py`. Se poi
   `strategia.py` importasse `apprendimento`, si avrebbe un ciclo. Ora i valori di partenza sono in
   `ATTUALI`, e il test controlla che restino uguali a quelli di `strategia.py`.
4. **Lentezza se chiamato a ogni turno.** Rileggeva tutti i JSON ogni volta. Ora c'è una cache per
   file, basata sulla data di modifica: i turni già letti non vengono riletti.
5. **Nessun valore pronto all'uso.** Ora `costanti()` restituisce valori già limitati agli intervalli
   sicuri, e senza eccezioni.

### Punti aperti, da verificare sui dati veri della prova

- **Il `kwp` dei membri potrebbe essere anch'esso un valore dichiarato.** In quel caso il rapporto viene
  sempre 1 e non insegna niente. Alternativa: stimare il kWp dalla produzione misurata e dall'indice solare.
- **Ingresso ritardato.** Si conta come accettata solo l'offerta seguita dall'ingresso nel turno dopo.
  Se i candidati entrano più tardi, la stima risulta bassa.
- **Effetto della comunità concorrente.** La strategia moltiplica `p` per 1,5 se il nostro listino batte
  quello della CER attuale del candidato. Qui questo effetto non viene tolto: per i candidati in altre
  CER la stima base può risultare un po' alta.
- **Selezione:** facciamo offerte solo ai candidati che la strategia ritiene migliori. Le stime valgono
  per quel tipo di candidati, non per tutti.
- **Stagionalità:** il consumo misurato in un turno d'inverno o d'estate non è il consumo medio annuo
  dichiarato. Con poche coppie l'errore pesa. La mediana su più turni lo riduce.
- **Registrazioni "sporche":** `costanti()` usa tutte le cartelle in `registrazioni/`. Se ci finiscono
  manche finte, di prova o giocate da un altro agente, le stime si sporcano. Sui dati finti del cruscotto,
  per esempio, la probabilità dei liberi scendeva al 9%. Lì vanno solo manche vere, oppure si usa
  `escludi=`.

## Come collegarlo al resto (proposta)

### 1. Strategia: costanti lette da `apprendimento`

Cambiamento minimo in `strategia.py`: le tre costanti diventano valori aggiornabili.

```python
import apprendimento

_costanti = dict(apprendimento.ATTUALI)

def aggiorna_costanti(escludi=None) -> dict:
    """Da chiamare a inizio manche (e volendo ogni qualche turno)."""
    _costanti.update(apprendimento.costanti(escludi=escludi))
    return _costanti

# in scegli_offerte e nelle stime dei candidati, al posto delle costanti:
p = _costanti["P_ACCETTA_ALTRA_CER"] if c["cer_attuale"] else _costanti["P_ACCETTA_LIBERO"]
kwp = c["kwp"] * _costanti["SCONTO_DICHIARAZIONI"]
```

Le costanti originali possono restare come documentazione: il test le confronta con `ATTUALI`.

### 2. Agente: quando aggiornare

Due possibilità:

- **A inizio manche** (consigliata per partire): in `agente.evento`, su `match_start`, si chiama
  `strategia.aggiorna_costanti()`. Si impara dalle manche precedenti, e durante la manche i valori restano
  fermi e prevedibili.
- **Anche durante la manche:** ogni 3-4 turni si richiama `aggiorna_costanti()`, così entrano anche i dati
  della manche in corso. Grazie alla cache costa poco, ma rende la strategia meno prevedibile da un turno
  all'altro.

In entrambi i casi conviene salvare le costanti usate nel diario del turno (`diario_XXX.json`), così si sa
sempre con quali valori è stata presa una decisione.

### 3. Cruscotto

Un riquadro "Cosa abbiamo imparato" con i valori attuali e stimati e il numero di dati su cui si basano.
Basta servire `apprendimento.stima()` da `cruscotto.py` su un nuovo indirizzo `/api/apprendimento`.

### 4. Gemini

Si possono aggiungere al riassunto per Gemini (`gestore_cer/consulta.py`) i valori stimati e il numero di
dati. Per esempio: "i candidati liberi accettano nel 46% dei casi (133 offerte)". Così Gemini sceglie
l'aggressività sapendo quanto rendono le offerte. Sono numeri calcolati da noi, quindi nessun rischio di
testi trappola.

### Protezioni già previste

- `costanti()` non solleva eccezioni e torna ai valori attuali in caso di problemi;
- i valori sono sempre dentro `INTERVALLI` (es. accettazione liberi tra 5% e 80%);
- il mescolamento con il valore attuale evita salti dovuti a pochi dati;
- `sicurezza.valida` resta comunque l'ultimo controllo su ogni decisione.

## Prossimi passi

1. Far girare `apprendimento.py` sulle registrazioni vere della prova (le ha Leonardo) e controllare i punti aperti.
2. Decidere con Leonardo se e come collegarlo a `strategia.py` (punto 1 della proposta).
3. Aggiungere le altre stime previste: produzione per kWp rispetto al sole, tariffa rispetto al prezzo,
   uscite dei membri e risposta dei consumi al listino.
