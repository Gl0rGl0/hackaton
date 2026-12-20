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
    # quota dell'incentivo al fondo sociale (minimo legale 0,05): il sociale pesa il 25% e rende molto nel punteggio
    "quota_sociale": 0.12,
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


def _numero_vero(valore) -> bool:
    """Un numero finito (i booleani non contano come numeri)."""
    return not isinstance(valore, bool) and isinstance(valore, (int, float)) and math.isfinite(valore)


def parametri(proposti: dict | None = None, finale: bool = False) -> dict:
    """Parametri validati: si parte dai default e si accetta dai proposti solo quello che è del tipo giusto, con
    i numeri riportati dentro gli intervalli. Qualunque valore strano torna al default."""
    validati = dict(PARAMETRI_FINALE if finale else PARAMETRI_DEFAULT)
    proposti = come_dict(proposti)
    for nome, (minimo, massimo) in (INTERVALLI_FINALE if finale else INTERVALLI).items():
        if nome in proposti and _numero_vero(proposti[nome]):
            validati[nome] = numero(proposti[nome], minimo, massimo)
    if proposti.get("fase") in FASI:
        validati["fase"] = proposti["fase"]
    if finale and proposti.get("piano") in PIANI:
        validati["piano"] = proposti["piano"]
    if isinstance(proposti.get("altre_cer"), bool):
        validati["altre_cer"] = proposti["altre_cer"]
    return validati
