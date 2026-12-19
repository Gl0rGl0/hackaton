"""Ultima barriera prima dell'invio: la decisione rispetta sempre i limits dell'arena e la cassa."""
from __future__ import annotations

import math

CATEGORIE = ("non_impresa", "impresa")
FASCE = 6
RISERVA_CASSA_EUR = 1500.0  # non usiamo mai l'ultimo pezzo di fido
MARGINE_SOCIALE = 1.05
PERMANENZA_MAX_SE_MANCA = 0.5


def _d(x) -> dict:
    return x if isinstance(x, dict) else {}


def _l(x) -> list:
    return x if isinstance(x, list) else []


def numero(x, lo: float = 0.0, hi: float = math.inf, default: float = 0.0) -> float:
    if isinstance(x, bool):
        return default
    try:
        v = float(x)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(v):
        return default
    return min(max(v, lo), hi)


def limite(obs: dict, chiave: str, default):
    v = _d(obs.get("limits")).get(chiave)
    return default if v is None else v


def candidati(obs: dict) -> list[dict]:
    return [c for c in _l(_d(obs.get("market")).get("candidates")) if isinstance(c, dict)]


def sociale_minimo(obs: dict) -> float:
    ytd = _d(_d(obs.get("cer")).get("year_to_date"))
    dovuto = MARGINE_SOCIALE * 0.05 * numero(ytd.get("incentivo_maturato"))
    return max(0.0, dovuto - numero(ytd.get("sociale")))


def cassa_eur(cer: dict) -> float:
    """Cassa in euro, debito compreso. In debito l'arena mette la cassa negativa e lo stesso importo in
    debt_cents: è lo stesso debito, non va sottratto due volte. Lo si sottrae solo se fosse diverso."""
    cassa = numero(cer.get("cash_cents"), -math.inf) / 100
    debito = numero(cer.get("debt_cents")) / 100
    if debito > 0 and abs(cassa + debito) > 0.01:
        return cassa - debito
    return cassa


def disponibile(obs: dict) -> float:
    """Quanto possiamo spendere in questo turno senza avvicinarci troppo al fido."""
    fido = numero(limite(obs, "fido_eur", 7500.0))
    return cassa_eur(_d(obs.get("cer"))) + fido - RISERVA_CASSA_EUR


def _serie(x, hi: float) -> list[float]:
    v = (_l(x) + [0.0] * FASCE)[:FASCE]
    return [round(numero(a, 0.0, hi), 4) for a in v]


def _listino(x, hi: float) -> dict:
    out = {}
    for c in CATEGORIE:
        cat = _d(_d(x).get(c))
        out[c] = {k: _serie(cat.get(k), hi) for k in ("immissione", "prelievo")}
    return out


def valida(d: dict, obs: dict, note: list[str] | None = None) -> dict:
    """Ricostruisce la decisione da zero: solo campi ammessi, valori nei limiti, spese entro il budget.
    Le correzioni fatte finiscono in `note`."""
    note = [] if note is None else note
    d = _d(d)

    listino_max = numero(limite(obs, "listino_max_eur_kwh", 0.0))
    # nelle osservazioni della prova questo limite mancava (c'era solo in match_start, 20 €/mese):
    # in sua assenza si ammette solo un valore piccolo, già usato dai bot (0,40)
    perm_max = numero(limite(obs, "permanenza_max_eur_mese", PERMANENZA_MAX_SE_MANCA))
    perm = _d(d.get("permanenza"))
    out = {
        "listino": _listino(d.get("listino"), listino_max),
        "permanenza": {k: round(numero(perm.get(k), 0.0, perm_max), 2)
                       for k in ("non_impresa_eur_mese", "impresa_eur_mese")},
    }
    if out["listino"] != d.get("listino"):
        note.append(f"listino corretto (tetto {listino_max} €/kWh)")

    budget = disponibile(obs)
    minimo = sociale_minimo(obs)
    sociale = numero(d.get("sociale_eur"))
    # il minimo legale passa prima di offerte e campagne
    if sociale > max(budget, minimo):
        note.append(f"sociale ridotto da {sociale:.2f} a {max(budget, minimo):.2f}")
        sociale = max(budget, minimo)
    out["sociale_eur"] = round(sociale, 2)
    budget -= sociale

    ids = {c.get("id") for c in candidati(obs) if isinstance(c.get("id"), str)}
    bonus_max = numero(limite(obs, "bonus_max_eur", 0.0))
    max_offerte = int(numero(limite(obs, "max_offerte", 0)))
    offerte = []
    for o in _l(d.get("offerte")):
        o = _d(o)
        cid, bonus = o.get("candidate_id"), round(numero(o.get("bonus_eur"), 0.0, bonus_max), 2)
        if cid not in ids or any(x["candidate_id"] == cid for x in offerte) or bonus <= 0:
            note.append(f"offerta scartata: {str(cid)[:20]}")
        elif len(offerte) >= max_offerte or bonus > budget:
            note.append(f"offerta {cid} oltre il numero massimo o il budget")
        else:
            offerte.append({"candidate_id": cid, "bonus_eur": bonus})
            budget -= bonus
    out["offerte"] = offerte

    tipi = {t for t in _l(limite(obs, "tipi_candidato", [])) if isinstance(t, str)}
    max_contatti = int(numero(limite(obs, "max_contatti", 0)))
    p_min = numero(limite(obs, "puntata_min_eur", 0.0))
    p_max = numero(limite(obs, "puntata_max_eur", 0.0))
    campagne = []
    for c in _l(d.get("campagne")):
        c = _d(c)
        tipo = c.get("tipo")
        contatti = int(numero(c.get("contatti"), 0, max_contatti))
        puntata = round(numero(c.get("puntata_eur"), p_min, p_max), 2)
        costo = contatti * puntata  # stima prudente: puntata per contatto
        if tipo not in tipi or any(x["tipo"] == tipo for x in campagne) or contatti < 1 or puntata <= 0:
            note.append(f"campagna scartata: {str(tipo)[:20]}")
        elif costo > budget:
            note.append(f"campagna {tipo} oltre il budget")
        else:
            campagne.append({"tipo": tipo, "contatti": contatti, "puntata_eur": puntata})
            budget -= costo
    out["campagne"] = campagne
    return out


def decisione_riserva(obs: dict) -> dict:
    """Nessuna spesa: listino e permanenza restano come sono, si versa solo il minimo sociale."""
    cer = _d(obs.get("cer"))
    return valida({"listino": cer.get("listino"), "permanenza": cer.get("permanenza"),
                   "sociale_eur": sociale_minimo(obs)}, obs)
