"""Quando chiamare Gemini. Non serve a ogni turno: la strategia in codice decide sempre, Gemini corregge
i suoi parametri al primo turno, ogni LLM_OGNI turni e quando succede qualcosa che il codice da solo
legge male. Tra una chiamata e l'altra si riusano i parametri dell'ultima risposta.

Variabili (.env, tutte facoltative):
    LLM_OGNI=1               turni fra una chiamata programmata e la successiva (1 = ogni turno)
    LLM_USCITI=4             membri usciti nell'ultimo turno che fanno scattare la chiamata
    LLM_USCITI_QUOTA=0.08    ...oppure questa quota dei membri
    LLM_CASSA_EUR=1500       budget disponibile (cassa + fido - riserva) sotto cui chiamare
    LLM_LISTINO_DELTA=0.02   variazione del premio massimo di un concorrente (€/kWh) che fa scattare
    LLM_ULTIMI=2             ultimi turni della manche: chiamata sempre
Solo dati numerici: i testi liberi (avvisi, note, motivi) non fanno mai scattare nulla.
"""
from __future__ import annotations

import json
import os

from cer.comuni import _d, _l, numero

from cer.cassa.disponibile import disponibile

_stato: dict = {}  # per manche: ultimo turno chiamato, ultimi parametri, listini e eventi visti


def _env(nome: str, default: float) -> float:
    try:
        return float(os.environ.get(nome, default))
    except ValueError:
        return default


def _premi_concorrenti(obs: dict) -> dict:
    cer_id = _d(obs.get("cer")).get("id")
    out = {}
    for x in _l(_d(obs.get("market")).get("cers")):
        x = _d(x)
        if x.get("id") is None or x.get("id") == cer_id:
            continue
        lst = _d(x.get("listino"))
        valori = [numero(v) for c in ("non_impresa", "impresa") for k in ("immissione", "prelievo")
                  for v in _l(_d(lst.get(c)).get(k))]
        out[str(x.get("id"))] = max(valori or [0.0])
    return out


def _eventi(obs: dict) -> str:
    """Firma degli eventi previsti: tipo e date, niente testo."""
    firme = []
    for e in _l(_d(obs.get("forecast")).get("eventi")):
        if isinstance(e, dict):
            firme.append({k: v for k, v in e.items() if isinstance(v, (int, float)) or k in ("tipo", "type", "giorno", "inizio", "fine", "da", "a")})
        else:
            firme.append(type(e).__name__)
    try:
        return json.dumps(firme, sort_keys=True, default=str)[:2000]
    except (TypeError, ValueError):
        return ""


def motivo_chiamata(obs: dict) -> str | None:
    """Il motivo per chiamare Gemini in questo turno, oppure None (si riusano i parametri precedenti)."""
    mid = str(obs.get("match_id"))
    st = _stato.setdefault(mid, {})
    tick = int(numero(obs.get("tick")))
    n = int(numero(obs.get("n_ticks")))
    cer = _d(obs.get("cer"))
    premi, eventi = _premi_concorrenti(obs), _eventi(obs)
    premi_prima, eventi_prima = st.get("premi"), st.get("eventi")
    st["premi"], st["eventi"] = premi, eventi

    ultimo = st.get("ultimo_tick")
    if ultimo is None or "parametri" not in st:
        return "primo turno"
    if n and tick >= n - int(_env("LLM_ULTIMI", 2)):
        return "ultimi turni"
    if tick - ultimo >= int(_env("LLM_OGNI", 1)):
        return "cadenza"
    usciti = len(_l(_d(cer.get("last_tick")).get("usciti")))
    membri = len(_l(cer.get("members")))
    if usciti >= _env("LLM_USCITI", 4) or (membri and usciti / (membri + usciti) >= _env("LLM_USCITI_QUOTA", 0.08)):
        return f"usciti {usciti}"
    if disponibile(obs) < _env("LLM_CASSA_EUR", 1500):
        return "cassa vicina al fido"
    if premi_prima:
        delta = max((abs(v - premi_prima.get(k, v)) for k, v in premi.items()), default=0.0)
        if delta >= _env("LLM_LISTINO_DELTA", 0.02):
            return f"concorrente ha cambiato listino ({delta:+.3f})"
    if eventi_prima is not None and eventi and eventi != eventi_prima and eventi != "[]":
        return "nuovi eventi previsti"
    return None


def ricorda(obs: dict, parametri: dict) -> None:
    st = _stato.setdefault(str(obs.get("match_id")), {})
    st["ultimo_tick"] = int(numero(obs.get("tick")))
    st["parametri"] = {k: v for k, v in parametri.items() if not str(k).startswith("_")}


def ultimi_parametri(obs: dict) -> dict | None:
    return _stato.get(str(obs.get("match_id")), {}).get("parametri")
