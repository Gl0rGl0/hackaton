"""Utilità comuni a tutti i moduli: accesso difensivo ai dati dell'osservazione (che può arrivare sporca o
ostile) e numeri sempre finiti dentro un intervallo. Nessuna funzione qui solleva."""
from __future__ import annotations

import math
from datetime import date

CATEGORIE = ("non_impresa", "impresa")
FASCE = 6


def come_dict(x) -> dict:
    """x se è un dict, altrimenti un dict vuoto."""
    return x if isinstance(x, dict) else {}


def come_lista(x) -> list:
    """x se è una lista, altrimenti una lista vuota."""
    return x if isinstance(x, list) else []


def numero(x, lo: float = 0.0, hi: float = math.inf, default: float = 0.0) -> float:
    """Numero finito tra lo e hi; default per bool, testo non numerico, NaN e infiniti."""
    if isinstance(x, bool):
        return default
    try:
        v = float(x)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(v):
        return default
    return min(max(v, lo), hi)


def data(x) -> date | None:
    """Data dai primi 10 caratteri (AAAA-MM-GG), None se non leggibile."""
    try:
        return date.fromisoformat(str(x)[:10])
    except (TypeError, ValueError):
        return None


def limite(obs: dict, chiave: str, default):
    """Valore di obs["limits"][chiave], default se manca."""
    v = come_dict(obs.get("limits")).get(chiave)
    return default if v is None else v


def candidati(obs: dict) -> list[dict]:
    """Candidati del mercato (solo i dict)."""
    return [c for c in come_lista(come_dict(obs.get("market")).get("candidates")) if isinstance(c, dict)]
