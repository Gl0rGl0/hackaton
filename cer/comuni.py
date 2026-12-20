"""Utilità comuni a tutti i moduli: accesso difensivo ai dati dell'osservazione (che può arrivare sporca o
ostile) e numeri sempre finiti dentro un intervallo. Nessuna funzione qui solleva."""
from __future__ import annotations

import math
from datetime import date

# Le due categorie di membri per cui la CER pubblica un listino e una quota di permanenza.
CATEGORIE = ("non_impresa", "impresa")
# Fasce orarie del listino, da 4 ore l'una, sempre in quest'ordine: 0-4, 4-8, 8-12, 12-16, 16-20, 20-24.
FASCE = 6


def come_dict(x) -> dict:
    """x se è un dict, altrimenti un dict vuoto."""
    return x if isinstance(x, dict) else {}


def come_lista(x) -> list:
    """x se è una lista, altrimenti una lista vuota."""
    return x if isinstance(x, list) else []


def numero(x, lo: float = 0.0, hi: float = math.inf, default: float = 0.0) -> float:
    """Numero finito tra `lo` (minimo) e `hi` (massimo); `default` per bool, testo non numerico, NaN e infiniti.

    I nomi corti dei parametri restano perché altri moduli li passano per nome."""
    if isinstance(x, bool):
        return default
    try:
        valore = float(x)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(valore):
        return default
    return min(max(valore, lo), hi)


def data(x) -> date | None:
    """Data dai primi 10 caratteri (AAAA-MM-GG), None se non leggibile."""
    try:
        return date.fromisoformat(str(x)[:10])
    except (TypeError, ValueError):
        return None


def limite(obs: dict, chiave: str, default):
    """Valore di obs["limits"][chiave], default se manca."""
    valore = come_dict(obs.get("limits")).get(chiave)
    return default if valore is None else valore


def candidati(obs: dict) -> list[dict]:
    """Candidati del mercato (solo i dict)."""
    elenco = come_lista(come_dict(obs.get("market")).get("candidates"))
    return [candidato for candidato in elenco if isinstance(candidato, dict)]
