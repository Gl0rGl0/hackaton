"""Gara fra più coppie chiave+modello Gemini: partono tutte insieme, vince la prima risposta valida
entro la finestra, le altre vengono cancellate. Se nessuna arriva in tempo decide il codice.

Configurazione nel .env:
    GEMINI_CANDIDATI=k2:vertex:gemini-3.5-flash:GOOGLE_API_KEY_2,k3:api:gemini-3.5-flash-lite:GOOGLE_API_KEY_3
        nome:modo:modello:VARIABILE_CON_LA_CHIAVE   (modo = vertex | api)
    GEMINI_FINESTRA_S=4
Senza GEMINI_CANDIDATI resta il percorso ADK di consulta.py.
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
from dataclasses import dataclass
from typing import Callable

from google import genai
from google.genai import types

import strategia

from .agent import ISTRUZIONI, RAGIONAMENTO, Parametri

log = logging.getLogger("gara")
_client: dict[str, genai.Client] = {}


@dataclass(frozen=True)
class Candidato:
    nome: str
    vertex: bool
    modello: str
    chiave: str


def candidati() -> list[Candidato]:
    out = []
    for voce in os.environ.get("GEMINI_CANDIDATI", "").split(","):
        parti = [p.strip() for p in voce.split(":")]
        if len(parti) != 4 or not all(parti):
            continue
        nome, modo, modello, var = parti
        chiave = os.environ.get(var, "")
        if not chiave:
            log.warning("candidato %s: variabile %s vuota, lo salto", nome, var)
            continue
        out.append(Candidato(nome, modo.lower() == "vertex", modello, chiave))
    return out


def finestra_s() -> float:
    try:
        return max(0.5, float(os.environ.get("GEMINI_FINESTRA_S", "4")))
    except ValueError:
        return 4.0


def _cliente(c: Candidato) -> genai.Client:
    k = f"{c.nome}:{c.vertex}"
    if k not in _client:
        _client[k] = genai.Client(vertexai=True, api_key=c.chiave) if c.vertex else genai.Client(vertexai=False, api_key=c.chiave)
    return _client[k]


def _config() -> types.GenerateContentConfig:
    kw = {}
    if RAGIONAMENTO:
        kw["thinking_config"] = types.ThinkingConfig(thinking_level=RAGIONAMENTO)
    return types.GenerateContentConfig(system_instruction=ISTRUZIONI, response_mime_type="application/json",
                                       response_schema=Parametri, **kw)


async def _una(c: Candidato, testo: str, add_usage: Callable | None) -> dict:
    t0 = time.monotonic()
    r = await _cliente(c).aio.models.generate_content(model=c.modello, contents=testo, config=_config())
    um = getattr(r, "usage_metadata", None)
    if um and add_usage:  # obbligatorio per la regia: anche le risposte arrivate e scartate
        add_usage(um.prompt_token_count or 0, um.candidates_token_count or 0, 1, c.modello)
    risposta = r.text or ""
    m = re.search(r"\{.*\}", risposta, re.S)
    grezzo = json.loads(m.group(0) if m else risposta)
    if not isinstance(grezzo, dict):
        raise ValueError("risposta non è un oggetto")
    p = strategia.parametri(grezzo)
    p["motivazione"] = str(grezzo.get("motivazione", ""))[:300]
    p["_fonte"] = f"{c.nome}/{c.modello} {time.monotonic() - t0:.1f}s"
    return p


async def proponi_gara(testo: str, timeout_s: float, add_usage: Callable | None = None,
                       lista: list[Candidato] | None = None) -> dict:
    lista = candidati() if lista is None else lista
    if not lista:
        raise RuntimeError("nessun candidato Gemini configurato")
    finestra = min(finestra_s(), timeout_s)
    compiti = {asyncio.create_task(_una(c, testo, add_usage)): c for c in lista}
    errori = []
    try:
        for fut in asyncio.as_completed(compiti, timeout=finestra):
            try:
                return await fut
            except asyncio.TimeoutError:
                raise
            except Exception as e:  # noqa: BLE001  (403, 429, 503, schema...: aspetto gli altri)
                errori.append(repr(e)[:120])
        raise RuntimeError(f"tutti i candidati falliti: {errori}")
    except asyncio.TimeoutError:
        raise asyncio.TimeoutError(f"nessuna risposta entro {finestra:.1f}s; errori: {errori}") from None
    finally:
        for t in compiti:
            if not t.done():
                t.cancel()
