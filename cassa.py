"""Pacchetto B: previsione dei prossimi saldi, semaforo di cassa, spendibile, budget a impegni, sociale. (Scheletro.)"""
from __future__ import annotations


def previsione(obs: dict, ctx: dict) -> dict:
    """Prossimi tre saldi mensili in due scenari.
    {"saldi": [{"data": "AAAA-MM-GG", "base": cassa_eur_dopo, "prudente": cassa_eur_dopo, "acconto": eur,
                "premi": eur, "rate": eur, "gestione": eur, ...}], "minima_base": eur, "minima_prudente": eur,
     "acconto_mese": eur atteso del mese corrente}"""
    return {}


def semaforo(obs: dict, ctx: dict) -> dict:
    """{"livello": "verde"|"giallo"|"arancione"|"rosso", "pavimento": eur, "riserva": eur,
        "tetto_premi": eur premi del mese ammessi o None, "budget_impegni": eur per bonus/campagne,
        "sociale_ammesso": "pieno"|"base"|"minimo", "spendibile": eur}"""
    return {}


def spendibile(obs: dict, ctx: dict) -> float:
    """Cassa netta − pavimento − riserva (B1), senza il doppio conteggio del debito."""
    raise NotImplementedError


def sociale(obs: dict, a, par: dict, ctx: dict) -> float:
    """Sociale puntuale (B5) e versamento finale (regola dell'utente). Usato da strategia se USA_SOCIALE."""
    raise NotImplementedError


def budget_offerte(obs: dict, a, par: dict, membri, listino, soc: float, perm_costo: float, ctx: dict) -> float:
    """Budget a impegni per offerte e campagne (B7). Usato da strategia se USA_CRISI."""
    raise NotImplementedError


def tetto_premi(listino: dict, a, obs: dict, membri, par: dict, ctx: dict, info: dict) -> None:
    """Tetto ai premi attesi sull'acconto atteso (B4) e tagli del semaforo. Usato se USA_CRISI."""
    return None
