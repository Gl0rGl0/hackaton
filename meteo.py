"""Pacchetto C: riconoscimento del maltempo dall'indice solare previsto contro la norma stagionale. (Scheletro.)"""
from __future__ import annotations


def riconosci(obs: dict, ctx: dict) -> dict:
    """{"fattore": indice/norma, "maltempo": bool, "p_maltempo": peso dello scenario di maltempo}."""
    return {"fattore": 1.0, "maltempo": False, "p_maltempo": ctx["cfg"].P_MALTEMPO}
