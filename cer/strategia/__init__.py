"""Strategia: decisione del turno (decisione.py), parametri che Gemini può spostare (parametri.py) e politiche
componibili per listino, premi, sociale, offerte e campagne (politiche.py)."""
from cer.strategia.decisione import applica_proposta, decide, memoria
from cer.strategia.parametri import FASI, INTERVALLI, PARAMETRI_DEFAULT, parametri
from cer.strategia.politiche import MANCHE_1, Politiche, politiche_da_config

__all__ = ["FASI", "INTERVALLI", "MANCHE_1", "PARAMETRI_DEFAULT", "Politiche", "applica_proposta", "decide",
           "memoria", "parametri", "politiche_da_config"]
