"""Pacchetto C: listino di partenza, prezzo di tenuta delle imprese, retention, listino d'attacco, limite per voce.
(Scheletro del passo 0: strategia chiama queste funzioni solo con USA_APERTURA.)"""
from __future__ import annotations


def obiettivo(listino: dict, a, obs: dict, membri: list, par: dict, ctx: dict, info: dict) -> None:
    """Modifica il listino calcolato prima dei tetti: partenza sostenibile (C5), tenuta imprese (C6),
    retention a 1,10 (C7), listino d'attacco (C8)."""
    return None


def limita_variazione(listino: dict, obs: dict, ctx: dict, info: dict) -> None:
    """Dopo i tetti: ogni voce cambia al massimo −CALO_MAX_VOCE / +AUMENTO_MAX_VOCE a turno (C3), e prima
    dell'apertura solo aumenti. Eccezione: semaforo rosso (un solo taglio deciso)."""
    return None
