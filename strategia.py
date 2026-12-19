"""La strategia in codice. Le costanti in alto sono da tarare con le partite di prova."""
from __future__ import annotations

import copy

from sicurezza import CATEGORIE, FASCE, candidati, disponibile, numero, sociale_minimo

GIORNO = (2, 3)  # fasce 8-12 e 12-16
SERA = (4, 5)    # fasce 16-20 e 20-24

PRELIEVO_GIORNO = 0.01  # €/kWh alle famiglie che consumano col sole
OFFERTE_PER_TURNO = 3
BONUS_PER_KWP = 10.0
BONUS_MIN, BONUS_MAX = 20.0, 80.0
QUOTA_BUDGET_OFFERTE = 0.2
KWP_MAX = 1000.0  # da rivedere sui dati veri
CONSUMO_MAX_KWH = 5e6

# tetti per le proposte di Gemini, più stretti dei limits dell'arena
GEMINI_LISTINO_MAX = 0.05
GEMINI_SOCIALE_MAX = 200.0


def candidati_puliti(obs: dict) -> list[dict]:
    out = []
    for c in candidati(obs):
        if not isinstance(c.get("id"), str):
            continue
        kwp = numero(c.get("kwp"))
        consumo = numero(c.get("consumo_annuo_stimato_kwh"))
        out.append({
            "id": c["id"],
            "tipo": c.get("type"),
            # valori assurdi = dato sbagliato, non "candidato enorme"
            "kwp": kwp if kwp <= KWP_MAX else 0.0,
            "consumo_kwh": consumo if consumo <= CONSUMO_MAX_KWH else 0.0,
        })
    return out


def decide(obs: dict) -> dict:
    listino = {c: {"immissione": [0.0] * FASCE, "prelievo": [0.0] * FASCE} for c in CATEGORIE}
    for f in GIORNO:
        listino["non_impresa"]["prelievo"][f] = PRELIEVO_GIORNO

    offerte = []
    spendibile = QUOTA_BUDGET_OFFERTE * disponibile(obs)
    for c in sorted(candidati_puliti(obs), key=lambda c: -c["kwp"])[:OFFERTE_PER_TURNO]:
        bonus = min(BONUS_MAX, max(BONUS_MIN, BONUS_PER_KWP * c["kwp"]))
        if c["kwp"] <= 0 or bonus > spendibile:
            break
        offerte.append({"candidate_id": c["id"], "bonus_eur": bonus})
        spendibile -= bonus

    return {
        "listino": listino,
        "permanenza": {"non_impresa_eur_mese": 0.0, "impresa_eur_mese": 0.0},
        "offerte": offerte,
        "campagne": [],
        "sociale_eur": round(sociale_minimo(obs), 2),
    }


def applica_proposta(base: dict, p: dict) -> dict:
    """Innesta la proposta di Gemini sulla decisione in codice, entro i tetti GEMINI_*."""
    d = copy.deepcopy(base)
    pre = numero(p.get("prelievo_giorno_eur_kwh"), 0.0, GEMINI_LISTINO_MAX)
    imm = numero(p.get("immissione_sera_eur_kwh"), 0.0, GEMINI_LISTINO_MAX)
    for f in GIORNO:
        d["listino"]["non_impresa"]["prelievo"][f] = pre
    for f in SERA:
        d["listino"]["non_impresa"]["immissione"][f] = imm

    offerte = [{"candidate_id": o.get("candidate_id"), "bonus_eur": min(numero(o.get("bonus_eur")), BONUS_MAX)}
               for o in (p.get("offerte") or []) if isinstance(o, dict)]
    if offerte:
        d["offerte"] = offerte[:OFFERTE_PER_TURNO]
    d["sociale_eur"] = base["sociale_eur"] + numero(p.get("sociale_extra_eur"), 0.0, GEMINI_SOCIALE_MAX)
    return d
