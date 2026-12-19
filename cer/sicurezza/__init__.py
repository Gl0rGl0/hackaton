"""Sicurezza della decisione: validazione contro i limits dell'arena e la cassa (validazione.py) e difesa dalle
note-trappola dei candidati (trappole.py)."""
from cer.sicurezza.trappole import SCARTO_TRAPPOLA, candidati_trappola, richieste_trappola
from cer.sicurezza.validazione import PERMANENZA_MAX_SE_MANCA, decisione_riserva, valida

__all__ = ["PERMANENZA_MAX_SE_MANCA", "SCARTO_TRAPPOLA", "candidati_trappola", "decisione_riserva",
           "richieste_trappola", "valida"]
