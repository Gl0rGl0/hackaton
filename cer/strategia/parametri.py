"""Parametri della strategia che Gemini può spostare, con gli intervalli ammessi. Qualunque valore strano torna
al default: è il filtro fra il modello e il codice."""
from __future__ import annotations

import math

from cer.comuni import come_dict, numero

# ---- parametri che Gemini può spostare (entro questi intervalli) ----
PARAMETRI_DEFAULT = {
    "aggressivita": 0.6,       # 0 prudente, 1 aggressivo: tetto di k e quota di spesa
    "fase": "auto",            # auto | produttori | consumatori
    "peso_consumatori": 0.3,   # peso dei consumatori nelle offerte quando la fase è "produttori"
    "quota_sociale": 0.12,     # quota dell'incentivo al fondo sociale (minimo legale 0,05): il sociale pesa il 25% e rende molto nel punteggio
    "permanenza_eur_mese": 0.5,
    "altre_cer": True,         # offerte anche a chi è in un'altra CER ma ha finito la permanenza minima
    "peso_incentivo": 0.5,     # quanto vale in più un kWh condiviso oltre alla tariffa (punteggio incentivo)
}
INTERVALLI = {
    "aggressivita": (0.0, 1.0),
    "peso_consumatori": (0.0, 1.0),
    "quota_sociale": (0.10, 0.12),
    "permanenza_eur_mese": (0.0, 2.0),
    "peso_incentivo": (0.0, 1.0),
}
FASI = ("auto", "produttori", "consumatori")

# manche finale: permanenza 1 € ai privati e 0,5 € alle imprese, fino a 3 € (piano, sezione 6)
PARAMETRI_FINALE = {**PARAMETRI_DEFAULT, "permanenza_eur_mese": 1.0, "permanenza_imprese_eur_mese": 0.5}
# Gemini può alzare la permanenza fino a 3 €, non scendere sotto i valori di partenza
INTERVALLI_FINALE = {**INTERVALLI, "permanenza_eur_mese": (1.0, 3.0), "permanenza_imprese_eur_mese": (0.5, 3.0)}
# piani della finale fra cui sceglie lo stratega (cer/strategia/finale.py, PIANI)
PIANI = ("equilibrio", "difesa", "presa", "prudente")
PARAMETRI_FINALE["piano"] = "equilibrio"


def parametri(p: dict | None = None, finale: bool = False) -> dict:
    """Parametri validati: qualunque valore strano torna al default."""
    out = dict(PARAMETRI_FINALE if finale else PARAMETRI_DEFAULT)
    p = come_dict(p)
    for k, (lo, hi) in (INTERVALLI_FINALE if finale else INTERVALLI).items():
        if k in p and not isinstance(p[k], bool) and isinstance(p[k], (int, float)) and math.isfinite(p[k]):
            out[k] = numero(p[k], lo, hi)
    if p.get("fase") in FASI:
        out["fase"] = p["fase"]
    if finale and p.get("piano") in PIANI:
        out["piano"] = p["piano"]
    if isinstance(p.get("altre_cer"), bool):
        out["altre_cer"] = p["altre_cer"]
    return out
