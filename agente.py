"""Agente di gara. Configurazione in .env (vedi .env.example), avvio: .venv/bin/python agente.py
La logica sta nel pacchetto cer (vedi STRUTTURA.md): qui solo il collegamento all'arena."""
from __future__ import annotations

import logging
import os
from pathlib import Path

from dotenv import load_dotenv

RADICE = Path(__file__).parent

# Il .env va caricato prima di importare il pacchetto cer: cer.config legge le variabili d'ambiente all'import.
load_dotenv(RADICE / ".env")

from arena_client import ArenaClient  # noqa: E402
from cer.registrazione import versione_codice  # noqa: E402
from cer.turno import Agente  # noqa: E402

USA_GEMINI = os.environ.get("USA_GEMINI", "0") == "1"
log = logging.getLogger("agente")


def main() -> None:
    """Collega l'Agente all'arena e resta in ascolto: a ogni osservazione risponde `Agente.decide`, gli altri
    messaggi (inizio e fine partita, ack) vanno ad `Agente.evento`."""
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    agente = Agente(usa_gemini=USA_GEMINI, versione=versione_codice(RADICE))
    agente.client = ArenaClient(
        os.environ["ARENA_URL"],
        os.environ["ARENA_TOKEN"],
        transport=os.environ.get("ARENA_TRANSPORT", "ws"),
        verify_tls=os.environ.get("ARENA_VERIFY_TLS", "1") != "0",
        on_event=agente.evento,
    )
    log.info("avvio, Gemini %s", "attivo" if USA_GEMINI else "spento")
    # resta collegato tra una manche e l'altra
    agente.client.run(agente.decide, stop_on_match_end=False)


if __name__ == "__main__":
    main()
