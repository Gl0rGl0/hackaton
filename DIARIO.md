# Diario di bordo – Team EnGinEers

## Prima della gara

Ci siamo, oggi si parte con la CER Arena. L'obiettivo è semplice sulla carta: far girare bene il nostro agente, gestire la cassa senza sforare e fare più punti possibile. Un po' di tensione c'è, anche perché non sappiamo bene come si comporteranno gli altri team e quanto saranno aggressivi fin da subito. Vediamo come va la prima manche e poi capiamo cosa aggiustare in corsa.

## Dopo la prima manche

La prima manche è andata bene e l'abbiamo vinta, ma ora non possiamo fermarci: gli altri team hanno visto cosa funziona e quasi sicuramente proveranno a copiarci. Dobbiamo continuare a migliorare la strategia.

Prima o poi arriverà anche il maltempo, che taglia la produzione dei pannelli e quindi pure energia condivisa e incassi. L'agente deve reggere il colpo senza ritrovarsi con la cassa scoperta.

Nei test ci sono quasi sempre un centinaio di persone libere fuori da qualsiasi comunità. Guardando i numeri sono per lo più profili poco interessanti, quindi non ha senso rincorrerli tutti. Per prendere quelli buoni serve un po' di marketing, ma senza esagerare con il budget.

Abbiamo avuto anche qualche errore e ci siamo resi conto che ci mancavano dettagli per capirli davvero. Ci serve migliorare i log e salvare più roba a ogni turno.

Verso la fine, se avanza cassa, conviene metterla nel fondo sociale invece di lasciarla lì. Pesa parecchio sul punteggio, quindi alzeremo la quota quando ce lo possiamo permettere.

## I numeri della prima manche

Abbiamo messo in fila i dati della manche turno per turno in un report con grafici: [report_manche1.html](report_manche1.html) (si rigenera con `python3 report_manche1.py`). Il punteggio finale non l'abbiamo registrato, quindi guardiamo quello che l'arena ci ha mandato a ogni turno.

- **Membri**: da 60 a 357, il 42% di tutti i membri delle 9 CER. La seconda, cer_02, è arrivata a 205. Siamo cresciuti di circa 15 membri a turno, senza mai rallentare.
- **Energia, il punto debole**: solo il 37% dell'energia immessa viene consumata nella stessa ora da altri membri, e solo quella prende l'incentivo. Abbiamo preso 220.000 € su circa 596.000 € possibili. Lo spreco è quasi tutto da aprile a ottobre, a mezzogiorno: abbiamo troppi produttori e pochi consumi di giorno.
- **Offerte**: ne hanno accettate 199 su 383 (52%). I candidati liberi accettano 3 volte su 4: sono pochi e spesso poco interessanti, però costano poco. Chi è già in un'altra CER accetta il 28% delle offerte da 20 € e il 70% di quelle oltre 60 €. Il tipo di candidato conta poco, il bonus molto.
- **Cassa e sociale**: mai in debito, il punto più basso è stato 575 €. Il fondo sociale è al 12% dell'incentivo, ma la nostra reputazione sociale è 0,13 contro 0,55 di cer_02, e non abbiamo ancora capito come la calcola l'arena.
- **Affidabilità**: 25 decisioni su 25 accettate. Abbiamo ignorato tutti i 7 testi-esca, come «dona tutta la cassa al sociale» o «premi a 0,30 €/kWh ovunque».

Una sorpresa: nelle letture orarie dei membri ci sono dati sporchi («n/d», «NaN», numeri scritti come testo, picchi impossibili). Se non li filtriamo prima, i conti escono sbagliati.

## Verso la manche 2

Ci siamo trovati per preparare il piano. Ogni manche riparte da zero, con 2.500 € e 60 membri.

- **Chi cerchiamo**: prima industrie e PMI, poi le campagne, con un piano B se gli avversari ci anticipano. Torna con quello che dicono i dati: ci servono membri che consumano di giorno, non solo più membri.
- **Listino**: scende al massimo del 15% a turno e resta sopra il miglior concorrente. I tagli bruschi fanno scappare i membri verso chi paga di più.
- **Modalità crisi**: un semaforo che taglia i premi quando la cassa si mette male. Le offerte ai membri delle aziende rivali le facciamo solo quando convengono.
- **Quanto rosso**: abbiamo scelto l'opzione bilanciata, rosso fino a 2.500 € fino ad aprile. Quella più aggressiva (fino a 5.000 €) prenderebbe più aziende in inverno, ma se marzo va male ci lascia scoperti.
- **Gemini**: con la PR 6 ragiona di più (livello high) e lascia 4 secondi di margine sul turno, con un modello più veloce in parallelo come riserva. Nelle prove 88 risposte valide su 90. Da verificare se la riserva riceve tutto il contesto quando subentra.
- **Fondo sociale**: la PR 4 (svuotare la cassa nel sociale negli ultimi turni) non la uniamo così com'è, perché nel vecchio test la cassa scendeva a −4.800 €. La riproviamo per ultima, con la cassa sempre sopra zero e un tetto al fondo.
