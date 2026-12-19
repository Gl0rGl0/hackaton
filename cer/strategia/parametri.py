"""Parametri della strategia che Gemini può spostare, con gli intervalli ammessi. Qualunque valore strano torna
al default: è il filtro fra il modello e il codice."""
from __future__ import annotations

import math

from cer.comuni import _d, numero

# ---- parametri che Gemini può spostare (entro questi intervalli) ----
PARAMETRI_DEFAULT = {
    "aggressivita": 0.6,       # 0 prudente, 1 aggressivo: tetto di k e quota di spesa
    "fase": "auto",            # auto | produttori | consumatori
    "peso_consumatori": 0.3,   # peso dei consumatori nelle offerte quando la fase è "produttori"
    "quota_sociale": 0.12,     # quota dell'incentivo al fondo sociale (minimo legale 0,05): il sociale pesa il 25% e rende molto nel punteggio
    "permanenza_eur_mese": 0.5,
    "altre_cer": True,         # offerte anche a chi è in un'altra CER ma ha finito la permanenza minima
    "peso_incentivo": 0.5,     # quanto vale in più un kWh condiviso oltre alla tariffa (punteggio incentivo)
    "pavimento_mercato": 1.0,  # USA_CONDIVISIONE: ogni voce >= questa frazione della media delle altre CER
    "priorita": "auto",        # USA_CONDIVISIONE: auto | crescita | mantenimento
}
INTERVALLI = {
    "aggressivita": (0.0, 1.0),
    "peso_consumatori": (0.0, 1.0),
    "quota_sociale": (0.10, 0.12),
    "permanenza_eur_mese": (0.0, 2.0),
    "peso_incentivo": (0.0, 1.0),
    "pavimento_mercato": (0.8, 1.3),
}
FASI = ("auto", "produttori", "consumatori")
PRIORITA = ("auto", "crescita", "mantenimento")


def parametri(p: dict | None = None) -> dict:
    """Parametri validati: qualunque valore strano torna al default."""
    out = dict(PARAMETRI_DEFAULT)
    p = _d(p)
    for k, (lo, hi) in INTERVALLI.items():
        if k in p and not isinstance(p[k], bool) and isinstance(p[k], (int, float)) and math.isfinite(p[k]):
            out[k] = numero(p[k], lo, hi)
    if p.get("fase") in FASI:
        out["fase"] = p["fase"]
    if isinstance(p.get("altre_cer"), bool):
        out["altre_cer"] = p["altre_cer"]
    if p.get("priorita") in PRIORITA:
        out["priorita"] = p["priorita"]
    return out
