# Dati CER Arena (fuori da git)

- `grezzi/<match_id>/`: copia integrale e in sola lettura di `registrazioni/` della repo (tick_NNN = osservazione del turno, decisione_NNN = decisione inviata, diario_NNN = fonte e parametri Gemini, match_start = messaggio di inizio).
- `puliti/<match_id>/`: stessa cosa, con i testi liberi (`nota`, `avvisi`, `motivo`) sostituiti da un segnaposto. Usare questa per le analisi.
- `log/`: log di agente.py copiati da /tmp.
- `partite.json`: registro delle partite e campo `usa`.
- `impronte.json`: dimensione e sha256 dei file grezzi e dei log.
- `analisi/`: tabelle per turno e script che le hanno prodotte.
Mai copiare qui il `.env`.
