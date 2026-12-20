"""Chiamata a Gemini durante la gara: riassunto senza testo libero, runner riusato, timeout."""
from __future__ import annotations

import asyncio
import json
import logging
import math
import os
import re
import time
from collections import Counter
from typing import Callable

from google.adk.runners import InMemoryRunner
from google.genai import types

from cer import strategia
from cer.cassa.disponibile import disponibile
from cer.comuni import come_dict, come_lista, numero
from cer.sociale.minimo import sociale_minimo

from .agente_adk import MODELLO, root_agent

log = logging.getLogger("gemini")
APP = "cer_arena"
CODICE = re.compile(r"[a-z0-9_]{1,40}")
CHIAVI_CON_TESTO = {"id", "fase"}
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


def riassumi(obs: dict) -> dict:
    """Riassunto già calcolato dal codice (strategia.decide deve essere girata su questa osservazione):
    numeri e codici, mai i testi liberi né le serie grezze."""
    cer = come_dict(obs.get("cer"))
    info = come_dict(strategia.memoria.get("info"))
    membri = [m for m in come_lista(cer.get("members")) if isinstance(m, dict)]
    ytd = come_dict(cer.get("year_to_date"))
    altre = []
    for x in come_lista(come_dict(obs.get("market")).get("cers"))[:10]:
        x = come_dict(x)
        if x.get("id") == cer.get("id"):
            continue
        lst = come_dict(x.get("listino"))
        altre.append({
            "id": x.get("id"), "membri": x.get("members"), "fiducia": x.get("fiducia"),
            "immissione_max": max([numero(v) for c in ("non_impresa", "impresa")
                                   for v in come_lista(come_dict(lst.get(c)).get("immissione"))] or [0.0]),
            "prelievo_max": max([numero(v) for c in ("non_impresa", "impresa")
                                 for v in come_lista(come_dict(lst.get(c)).get("prelievo"))] or [0.0]),
        })
    off = come_dict(info.get("offerte"))
    return solo_dati({
        "turno": obs.get("tick"),
        "turni_totali": obs.get("n_ticks"),
        "cassa_eur": numero(cer.get("cash_cents"), -math.inf) / 100,
        "debito_eur": numero(cer.get("debt_cents")) / 100,
        "fido_eur": come_dict(obs.get("limits")).get("fido_eur"),
        "budget_disponibile_eur": round(disponibile(obs), 2),
        "sociale_minimo_eur": round(sociale_minimo(obs), 2),
        "da_inizio_anno": {k: ytd.get(k) for k in ("incentivo_maturato", "sociale", "energia_condivisa_kwh",
                                                    "energia_immessa_kwh", "pagato_imprese")},
        "membri_per_tipo": dict(Counter(str(m.get("type")) for m in membri)),
        "kwp_totali": round(sum(numero(m.get("kwp"), 0, 1000) for m in membri), 1),
        "usciti_ultimo_turno": len(come_lista(come_dict(cer.get("last_tick")).get("usciti"))),
        "entrati_ultimo_turno": len(come_lista(come_dict(cer.get("last_tick")).get("entrati"))),
        "tariffa_eur_kwh": info.get("tariffa"),
        "quota_condivisa_marginale_immissione_per_fascia": info.get("m_imm"),
        "quota_condivisa_marginale_prelievo_per_fascia": info.get("m_pre"),
        "fase_consumatori_attiva": info.get("fase2"),
        "entrata_attesa_turno_eur": info.get("entrata_attesa"),
        "costo_listino_atteso_turno_eur": info.get("costo_listino"),
        "membri_a_rischio_uscita": len(come_lista(info.get("a_rischio"))),
        "k_immissione": info.get("k_imm"),
        "offerte_proposte": len(come_lista(off.get("scelti"))),
        "candidati_utili": off.get("valutati"),
        "altre_cer": altre,
        "parametri_attuali": info.get("parametri"),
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
    grezzo = json.loads(m.group(0) if m else risposta)
    if not isinstance(grezzo, dict):
        raise ValueError("risposta non è un oggetto")
    # solo i parametri noti, già ripuliti; la motivazione resta solo per il log
    p = strategia.parametri(grezzo)
    p["motivazione"] = str(grezzo.get("motivazione", ""))[:300]
    return p


def _env_f(nome: str, default: float) -> float:
    try:
        return float(os.environ.get(nome, default))
    except ValueError:
        return default


async def a_cascata(testo: str, timeout_s: float, add_usage: Callable | None = None, compito=None) -> dict:
    """Catena di ripiego dell'LLM, tutta dentro timeout_s:
    1. gara fra le chiavi e i modelli configurati (o ADK con un modello solo) in GEMINI_QUOTA_PRIMO del tempo;
    2. se non risponde o dà errore e resta almeno GEMINI_RIPIEGO_MIN_S: i modelli più veloci al livello base;
    3. altrimenti solleva e il chiamante decide in codice (turno.py: parametri dell'ultima risposta o base)."""
    from . import gara
    t0 = time.monotonic()
    lista = gara.candidati()
    if compito is not None and not lista:
        raise RuntimeError("lo stratega richiede GEMINI_CANDIDATI (il percorso ADK ha uno schema fisso)")
    primo = max(0.5, timeout_s * min(1.0, max(0.3, _env_f("GEMINI_QUOTA_PRIMO", 0.75))))
    try:
        if lista:  # più chiavi/modelli in parallelo: vince il primo entro GEMINI_FINESTRA_S
            return await gara.proponi_gara(testo, primo, add_usage, lista, compito=compito)
        return await asyncio.wait_for(_chiedi(testo, add_usage), primo)
    except Exception as e:  # noqa: BLE001  (timeout, 429, 503, schema: si prova il modello più veloce)
        resto = timeout_s - (time.monotonic() - t0) - 0.2
        if not lista or resto < _env_f("GEMINI_RIPIEGO_MIN_S", 1.5):
            raise
        log.warning("LLM: primo tentativo fallito (%r), ripiego sul modello più veloce per %.1fs", e, resto)
        return await gara.ripiego(testo, resto, add_usage, lista, compito=compito)


async def proponi(obs: dict, timeout_s: float, add_usage: Callable | None = None) -> dict:
    testo = json.dumps(riassumi(obs), ensure_ascii=False)
    return await a_cascata(testo, timeout_s, add_usage)
