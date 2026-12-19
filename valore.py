"""Pacchetto C: valore in avanti di un membro o candidato. (Scheletro del passo 0.)"""
from __future__ import annotations


def in_avanti(profilo: dict, ctx: dict) -> dict:
    """profilo: {"tipo", "kwp", "consumo_kwh", "batteria_kwh"} (valori dichiarati o misurati).
    Ritorna {"incentivo_eur": incentivo lordo atteso nel resto dell'anno, "per_periodo": [eur per turno rimasto],
             "kwh_condivisi": kwh nel resto dell'anno}."""
    return {"incentivo_eur": 0.0, "per_periodo": [], "kwh_condivisi": 0.0}
