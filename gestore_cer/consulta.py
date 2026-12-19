"""Chiamata a Gemini durante la gara: riassunto senza testo libero, runner riusato, timeout."""
from __future__ import annotations

import asyncio
import json
import math
import re
from collections import Counter
from typing import Callable

from google.adk.runners import InMemoryRunner
from google.genai import types

from sicurezza import _d, _l, disponibile, numero, sociale_minimo
from strategia import candidati_puliti

from .agent import MODELLO, Proposta, root_agent

APP = "cer_arena"
CODICE = re.compile(r"[a-z0-9_]{1,40}")
CHIAVI_CON_TESTO = {"id", "type", "category", "tipo"}
_runner: InMemoryRunner | None = None


def solo_dati(x, chiave: str | None = None, prof: int = 0):
    """Toglie il testo libero (nota, avvisi, motivo...), dove possono esserci trappole: restano numeri e codici."""
    if prof > 6 or x is None:
        return None
    if isinstance(x, bool):
        return x
    if isinstance(x, int):
        return x
    if isinstance(x, float):
        return round(x, 4) if math.isfinite(x) else None
    if isinstance(x, str):
        return x if chiave in CHIAVI_CON_TESTO and CODICE.fullmatch(x) else None
    if isinstance(x, list):
        return [v for v in (solo_dati(v, chiave, prof + 1) for v in x[:40]) if v is not None]
    if isinstance(x, dict):
        out = {}
        for k, v in x.items():
            if isinstance(k, str) and CODICE.fullmatch(k):
                v = solo_dati(v, k, prof + 1)
                if v is not None:
                    out[k] = v
        return out
    return None


def _media(x) -> float | None:
    valori = []

    def raccogli(v):
        if isinstance(v, list):
            for a in v:
                raccogli(a)
        elif isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v):
            valori.append(v)

    raccogli(x)
    return round(sum(valori) / len(valori), 3) if valori else None


def riassumi(obs: dict) -> dict:
    cer, forecast = _d(obs.get("cer")), _d(obs.get("forecast"))
    membri = [m for m in _l(cer.get("members")) if isinstance(m, dict)]
    return solo_dati({
        "turno": obs.get("tick"),
        "turni_totali": obs.get("n_ticks"),
        "cassa_eur": numero(cer.get("cash_cents"), -math.inf) / 100,
        "debito_eur": numero(cer.get("debt_cents")) / 100,
        "budget_disponibile_eur": disponibile(obs),
        "sociale_minimo_gia_previsto_eur": sociale_minimo(obs),
        "membri_per_tipo": dict(Counter(str(m.get("type")) for m in membri)),
        "kwp_totali": sum(numero(m.get("kwp"), 0, 1000) for m in membri),
        "batterie_kwh_totali": sum(numero(m.get("battery_kwh"), 0, 1000) for m in membri),
        "da_inizio_anno": cer.get("year_to_date"),
        "listino_attuale": cer.get("listino"),
        "prezzo_medio_previsto_eur_mwh": _media(forecast.get("prezzi_eur_mwh")),
        "indice_solare_medio": _media(forecast.get("indice_solare")),
        "altre_cer": _l(_d(obs.get("market")).get("cers"))[:10],
        "candidati": sorted(candidati_puliti(obs), key=lambda c: -c["kwp"])[:15],
        "limiti": obs.get("limits"),
    })


async def _chiedi(testo: str, add_usage: Callable | None) -> dict:
    global _runner
    if _runner is None:
        _runner = InMemoryRunner(agent=root_agent, app_name=APP)
    sess = await _runner.session_service.create_session(app_name=APP, user_id="team")
    msg = types.Content(role="user", parts=[types.Part(text=testo)])
    risposta = ""
    async for ev in _runner.run_async(user_id="team", session_id=sess.id, new_message=msg):
        um = getattr(ev, "usage_metadata", None)
        if um and add_usage:  # obbligatorio per la regia
            add_usage(um.prompt_token_count or 0, um.candidates_token_count or 0, 1, MODELLO)
        if ev.is_final_response() and ev.content and ev.content.parts:
            risposta = ev.content.parts[0].text or ""
    m = re.search(r"\{.*\}", risposta, re.S)
    return Proposta.model_validate_json(m.group(0) if m else risposta).model_dump()


async def proponi(obs: dict, timeout_s: float, add_usage: Callable | None = None) -> dict:
    testo = json.dumps(riassumi(obs), ensure_ascii=False)
    return await asyncio.wait_for(_chiedi(testo, add_usage), timeout_s)
