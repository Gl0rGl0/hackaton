"""Gara fra più coppie chiave+modello Gemini: partono tutte insieme, vince la prima risposta valida
entro la finestra, le altre vengono cancellate. Se nessuna arriva in tempo decide il codice.

Configurazione nel .env:
    GEMINI_CANDIDATI=k2:vertex:gemini-3.5-flash:GOOGLE_API_KEY_2,k3:api:gemini-3.5-flash-lite:GOOGLE_API_KEY_3
        nome:modo:modello:VARIABILE_CON_LA_CHIAVE   (modo = vertex | api)
    GEMINI_FINESTRA_S=4
Senza GEMINI_CANDIDATI resta il percorso ADK di consulta.py.

Ragionamento adattivo (GEMINI_LIVELLO_ADATTIVO=1): ogni candidato usa il livello di ragionamento più alto
la cui latenza misurata (p90, tabella LATENZE_P90 o GEMINI_LATENZE) sta nella finestra del turno.
Le chiamate "alte" hanno una riserva: GEMINI_RISERVA_N candidati veloci partono anche al livello base
(GEMINI_RAGIONAMENTO). La gara aspetta la risposta del livello più alto ancora in corsa; se a fine
finestra quella non è arrivata (o è fallita) vince la migliore già arrivata, anche se di livello base.
    GEMINI_LIVELLO_ADATTIVO=1     interruttore (0 = tutti al livello base, come prima)
    GEMINI_LIVELLO_MAX=high       livello più alto ammesso (low | medium | high)
    GEMINI_RISERVA_N=2            candidati che corrono anche al livello base quando il loro livello è più alto
    GEMINI_LATENZE={"gemini-3.5-flash-lite": {"low": 2, "medium": 4, "high": 8}}   (facoltativo, secondi p90)
    GEMINI_MAX_TOKEN=16384        tetto dei token in uscita, ragionamento compreso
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

from cer import strategia

from .agente_adk import ISTRUZIONI, RAGIONAMENTO, Parametri

log = logging.getLogger("gara")
_client: dict[str, genai.Client] = {}

LIVELLI = ("minimal", "low", "medium", "high")
# Secondi, p90 misurato il 19/12/2026 (6 giri per livello, riassunto vero dei turni 0, 5 e 12 della manche 1,
# i 5 candidati in parallelo come in gara), arrotondato per eccesso. Code lunghe viste: 3.8-flash high fino
# a 50 s, low fino a 22 s; le copre la riserva al livello base. Un modello assente qui resta al livello base.
LATENZE_P90: dict[str, dict[str, float]] = {
    "gemini-3.5-flash-lite": {"low": 1.5, "medium": 3.5, "high": 6.0},
    "gemini-3.5-flash": {"low": 2.0, "medium": 8.0, "high": 8.0},
    "gemini-3.8-flash": {"low": 5.5, "medium": 10.0, "high": 20.0},
}


@dataclass(frozen=True)
class Compito:
    """Cosa si chiede al modello: istruzioni di sistema, schema chiuso della risposta e funzione che la ripulisce
    (dal JSON grezzo a un dizionario di valori noti; solleva se la risposta non serve)."""
    istruzioni: str
    schema: object
    analizza: Callable[[dict], dict]


def _parametri(grezzo: dict) -> dict:
    p = strategia.parametri(grezzo)
    p["motivazione"] = str(grezzo.get("motivazione", ""))[:300]
    return p


PARAMETRI = Compito(ISTRUZIONI, Parametri, _parametri)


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


def _env_f(nome: str, default: float) -> float:
    try:
        return float(os.environ.get(nome, default))
    except ValueError:
        return default


def finestra_s() -> float:
    return max(0.5, _env_f("GEMINI_FINESTRA_S", 4.0))


def adattivo() -> bool:
    return os.environ.get("GEMINI_LIVELLO_ADATTIVO", "0").strip().lower() in ("1", "true", "si", "sì")


def livello_base() -> str:
    lv = (RAGIONAMENTO or "low").strip().lower()
    return lv if lv in LIVELLI else "low"


def latenze() -> dict[str, dict[str, float]]:
    tab = {m: dict(v) for m, v in LATENZE_P90.items()}
    grezzo = os.environ.get("GEMINI_LATENZE", "").strip()
    if grezzo:
        try:
            extra = json.loads(grezzo)
            for m, v in (extra.items() if isinstance(extra, dict) else []):
                if isinstance(v, dict):
                    tab.setdefault(str(m), {}).update(
                        {str(k).lower(): float(s) for k, s in v.items() if isinstance(s, (int, float))})
        except (ValueError, TypeError):
            log.warning("GEMINI_LATENZE non è un JSON valido, uso la tabella in codice")
    return tab


def scegli_livello(modello: str, finestra: float, tab: dict | None = None) -> str:
    """Il livello più alto (fino a GEMINI_LIVELLO_MAX) la cui latenza p90 sta nella finestra; altrimenti il base."""
    base = livello_base()
    if not adattivo():
        return base
    tab = latenze() if tab is None else tab
    massimo = os.environ.get("GEMINI_LIVELLO_MAX", "high").strip().lower()
    massimo = massimo if massimo in LIVELLI else "high"
    lat = tab.get(modello, {})
    scelto = base
    for lv in LIVELLI[LIVELLI.index(base) + 1: LIVELLI.index(massimo) + 1]:
        s = lat.get(lv)
        if s is not None and s <= finestra:
            scelto = lv
    return scelto


def piano(lista: list[Candidato], finestra: float) -> list[tuple[Candidato, str]]:
    """Le chiamate da lanciare: (candidato, livello). Più la riserva al livello base, se serve."""
    base = livello_base()
    tab = latenze()
    chiamate = [(c, scegli_livello(c.modello, finestra, tab)) for c in lista]
    alzati = [c for c, lv in chiamate if lv != base]
    n = max(0, int(_env_f("GEMINI_RISERVA_N", 2)))
    if alzati and n:
        # i più veloci al livello base fanno da riserva
        veloci = sorted(alzati, key=lambda c: tab.get(c.modello, {}).get(base, 99.0))[:n]
        chiamate += [(c, base) for c in veloci]
    return chiamate


def _cliente(c: Candidato) -> genai.Client:
    k = f"{c.nome}:{c.vertex}"
    if k not in _client:
        _client[k] = genai.Client(vertexai=True, api_key=c.chiave) if c.vertex else genai.Client(vertexai=False, api_key=c.chiave)
    return _client[k]


def _config(livello: str | None = None, compito: Compito | None = None) -> types.GenerateContentConfig:
    compito = compito or PARAMETRI
    kw = {}
    livello = livello or (RAGIONAMENTO or None)
    if livello:
        kw["thinking_config"] = types.ThinkingConfig(thinking_level=livello)
    max_tok = int(_env_f("GEMINI_MAX_TOKEN", 16384))
    if max_tok > 0:  # comprende i token di ragionamento: troppo basso tronca la risposta
        kw["max_output_tokens"] = max_tok
    return types.GenerateContentConfig(system_instruction=compito.istruzioni, response_mime_type="application/json",
                                       response_schema=compito.schema, **kw)


async def _una(c: Candidato, testo: str, add_usage: Callable | None, livello: str | None = None,
               compito: Compito | None = None) -> dict:
    t0 = time.monotonic()
    r = await _cliente(c).aio.models.generate_content(model=c.modello, contents=testo,
                                                      config=_config(livello, compito))
    um = getattr(r, "usage_metadata", None)
    if um and add_usage:  # obbligatorio per la regia: anche le risposte arrivate e scartate
        uscita = (um.candidates_token_count or 0) + (getattr(um, "thoughts_token_count", None) or 0)
        add_usage(um.prompt_token_count or 0, uscita, 1, c.modello)
    risposta = r.text or ""
    m = re.search(r"\{.*\}", risposta, re.S)
    grezzo = json.loads(m.group(0) if m else risposta)
    if not isinstance(grezzo, dict):
        raise ValueError("risposta non è un oggetto")
    p = (compito or PARAMETRI).analizza(grezzo)
    p["_fonte"] = f"{c.nome}/{c.modello}/{livello or RAGIONAMENTO} {time.monotonic() - t0:.1f}s"
    return p


async def proponi_gara(testo: str, timeout_s: float, add_usage: Callable | None = None,
                       lista: list[Candidato] | None = None, compito: Compito | None = None) -> dict:
    lista = candidati() if lista is None else lista
    if not lista:
        raise RuntimeError("nessun candidato Gemini configurato")
    finestra = min(finestra_s(), timeout_s)
    chiamate = piano(lista, finestra)
    rango = {lv: i for i, lv in enumerate(LIVELLI)}
    compiti = {asyncio.create_task(_una(c, testo, add_usage, lv, compito=compito)): rango.get(lv, 0) for c, lv in chiamate}
    if len(chiamate) != len(lista) or any(lv != livello_base() for _, lv in chiamate):
        log.info("gara in %.1fs: %s", finestra, ", ".join(f"{c.nome}/{lv}" for c, lv in chiamate))
    errori: list[str] = []
    migliore: tuple[int, dict] | None = None
    in_corsa = set(compiti)
    fine = time.monotonic() + finestra
    try:
        while in_corsa:
            # basta aspettare se nessuna chiamata ancora in corsa può dare un livello più alto della migliore
            if migliore is not None and migliore[0] >= max(compiti[t] for t in in_corsa):
                break
            resto = fine - time.monotonic()
            if resto <= 0:
                break
            fatti, in_corsa = await asyncio.wait(in_corsa, timeout=resto, return_when=asyncio.FIRST_COMPLETED)
            for t in sorted(fatti, key=lambda t: -compiti[t]):
                try:
                    p = t.result()
                except Exception as e:  # noqa: BLE001  (403, 429, 503, schema...: aspetto gli altri)
                    errori.append(repr(e)[:120])
                    continue
                if migliore is None or compiti[t] > migliore[0]:
                    migliore = (compiti[t], p)
        if migliore is not None:
            return migliore[1]
        if in_corsa:
            raise asyncio.TimeoutError(f"nessuna risposta entro {finestra:.1f}s; errori: {errori}")
        raise RuntimeError(f"tutti i candidati falliti: {errori}")
    finally:
        for t in compiti:
            if not t.done():
                t.cancel()


async def ripiego(testo: str, timeout_s: float, add_usage: Callable | None = None,
                  lista: list[Candidato] | None = None, n: int = 2, compito: Compito | None = None) -> dict:
    """Secondo tentativo dopo una gara fallita o scaduta: i modelli più veloci (latenza misurata al livello base),
    al livello base, su chiavi diverse. Vince la prima risposta valida entro timeout_s; altrimenti solleva e
    decide il codice."""
    lista = candidati() if lista is None else lista
    if not lista or timeout_s <= 0:
        raise RuntimeError("nessun ripiego possibile")
    base = livello_base()
    tab = latenze()
    veloci = sorted(lista, key=lambda c: tab.get(c.modello, {}).get(base, 99.0))[:max(1, n)]
    compiti = [asyncio.create_task(_una(c, testo, add_usage, base, compito=compito)) for c in veloci]
    errori: list[str] = []
    fine = time.monotonic() + timeout_s
    try:
        in_corsa = set(compiti)
        while in_corsa:
            resto = fine - time.monotonic()
            if resto <= 0:
                break
            fatti, in_corsa = await asyncio.wait(in_corsa, timeout=resto, return_when=asyncio.FIRST_COMPLETED)
            for t in fatti:
                try:
                    p = t.result()
                except Exception as e:  # noqa: BLE001
                    errori.append(repr(e)[:120])
                    continue
                p["_fonte"] = "ripiego " + str(p.get("_fonte", ""))
                return p
        raise asyncio.TimeoutError(f"ripiego senza risposta in {timeout_s:.1f}s; errori: {errori}")
    finally:
        for t in compiti:
            if not t.done():
                t.cancel()
