"""Pacchetto A: lettura robusta dell'osservazione e limiti uniti a match_start. (Scheletro del passo 0.)"""
from __future__ import annotations

from sicurezza import _d


def limiti(obs: dict, ctx: dict) -> dict:
    """limits del turno uniti a quelli di match_start (A5): il turno vince, match_start riempie i buchi
    (permanenza_max_eur_mese manca nei turni) e tipi_candidato può stare in cima a match_start."""
    ms = _d(ctx.get("match_start"))
    out = dict(_d(ms.get("limits")))
    if "tipi_candidato" not in out and isinstance(ms.get("tipi_candidato"), list):
        out["tipi_candidato"] = ms["tipi_candidato"]
    out.update({k: v for k, v in _d(_d(obs).get("limits")).items() if v is not None})
    return out


def controlla(obs: dict, ctx: dict) -> list[str]:
    """Controlla tipi e intervalli dei blocchi dell'osservazione; ritorna le anomalie (A4). Da completare in A."""
    return []
