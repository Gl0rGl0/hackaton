"""Sociale a rate (manche 1): quota_sociale dell'incentivo maturato, recuperando metà del ritardo per turno,
mai oltre il 20% del disponibile e mai sotto il minimo legale."""
from __future__ import annotations

from cer.cassa.disponibile import disponibile
from cer.comuni import come_dict, numero
from cer.sociale.minimo import sociale_minimo


def sociale(obs: dict, a, par: dict, ctx: dict | None = None) -> float:
    ytd = come_dict(come_dict(obs.get("cer")).get("year_to_date"))
    obiettivo = par["quota_sociale"] * numero(ytd.get("incentivo_maturato"))
    extra = max(0.0, obiettivo - numero(ytd.get("sociale")))
    if a.turni_rimasti > 1:
        extra *= 0.5  # a rate: metà del ritardo per turno
    budget = max(0.0, disponibile(obs))
    return round(max(sociale_minimo(obs), min(extra, 0.2 * budget)), 2)
