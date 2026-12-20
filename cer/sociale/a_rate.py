"""Sociale a rate (manche 1): quota_sociale dell'incentivo maturato, recuperando metà del ritardo per turno,
mai oltre il 20% del disponibile e mai sotto il minimo legale."""
from __future__ import annotations

from cer.cassa.disponibile import disponibile
from cer.comuni import come_dict, numero
from cer.sociale.minimo import sociale_minimo

# Parte del ritardo sull'obiettivo che si recupera a ogni turno (all'ultimo turno si recupera tutto).
QUOTA_RITARDO_PER_TURNO = 0.5
# Il versamento oltre il minimo legale non supera questa quota del disponibile del turno.
QUOTA_MAX_DEL_DISPONIBILE = 0.2


def sociale(obs: dict, analisi, par: dict, ctx: dict | None = None) -> float:
    """Euro da versare al fondo sociale in questo turno, arrotondati al centesimo.

    L'obiettivo è par["quota_sociale"] dell'incentivo maturato da inizio anno; `ctx` non serve (la firma è
    quella comune alle politiche del sociale)."""
    da_inizio_anno = come_dict(come_dict(obs.get("cer")).get("year_to_date"))
    obiettivo = par["quota_sociale"] * numero(da_inizio_anno.get("incentivo_maturato"))
    ritardo = max(0.0, obiettivo - numero(da_inizio_anno.get("sociale")))
    if analisi.turni_rimasti > 1:
        ritardo *= QUOTA_RITARDO_PER_TURNO  # a rate: metà del ritardo per turno
    budget = max(0.0, disponibile(obs))
    return round(max(sociale_minimo(obs), min(ritardo, QUOTA_MAX_DEL_DISPONIBILE * budget)), 2)
