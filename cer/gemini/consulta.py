"""Chiamata a Gemini durante la gara: riassunto senza testo libero, runner riusato, timeout."""
from __future__ import annotations

import asyncio
import json
import logging
import math
import re
import time
from collections import Counter
from typing import Callable

from google.adk.runners import InMemoryRunner
from google.genai import types

from cer import strategia
from cer.cassa.disponibile import disponibile
from cer.comuni import CATEGORIE, come_dict, come_lista, numero
from cer.sociale.minimo import sociale_minimo

from . import gara, numero_da_env
from .agente_adk import MODELLO, root_agent

log = logging.getLogger("gemini")
APP = "cer_arena"
UTENTE = "team"
_runner: InMemoryRunner | None = None  # runner ADK, creato alla prima chiamata e poi riusato

# --- cosa passa da solo_dati
CODICE = re.compile(r"[a-z0-9_]{1,40}")   # forma di un codice: minuscole, cifre e trattino basso
CHIAVI_CON_TESTO = {"id", "fase", "piano"}  # le sole chiavi sotto cui una stringa (in forma di codice) può restare
MAX_CHIAVI_DICT = 64
PROFONDITA_MAX = 6                        # livelli di annidamento tenuti; più giù si scarta
ELEMENTI_LISTA_MAX = 40                   # di ogni lista si guardano i primi elementi
DECIMALI = 4                              # cifre decimali dei numeri mandati al modello

# --- riassunto
ALTRE_CER_MAX = 10                        # concorrenti del mercato guardati per il riassunto
KWP_MAX_PER_MEMBRO = 1000                 # kWp: un valore più alto è un dato sporco e viene tagliato
VOCI_DA_INIZIO_ANNO = ("incentivo_maturato", "sociale", "energia_condivisa_kwh", "energia_immessa_kwh",
                       "pagato_imprese")

# --- tempi della catena di ripiego (secondi, o quote del tempo del turno)
QUOTA_PRIMO_TENTATIVO = 0.75              # GEMINI_QUOTA_PRIMO: parte del tempo data al primo tentativo...
QUOTA_PRIMO_MINIMA, QUOTA_PRIMO_MASSIMA = 0.3, 1.0   # ...riportata in questo intervallo
PRIMO_TENTATIVO_MINIMO_S = 0.5
MARGINE_PRIMA_DEL_RIPIEGO_S = 0.2         # tolto al tempo rimasto prima di decidere se lanciare il ripiego
RIPIEGO_MINIMO_S = 1.5                    # GEMINI_RIPIEGO_MIN_S: con meno tempo il ripiego non parte


def solo_dati(valore, chiave: str | None = None, profondita: int = 0):
    """Toglie il testo libero (nota, avvisi, motivo...), dove possono esserci trappole: restano numeri e codici.

    Ritorna la copia ripulita di `valore`, oppure None se va scartato. `chiave` è la chiave del dizionario sotto
    cui sta il valore: una stringa resta solo sotto una chiave di CHIAVI_CON_TESTO e solo se ha la forma di un
    codice. Di un dizionario restano le chiavi in forma di codice, di una lista i primi ELEMENTI_LISTA_MAX
    elementi; i numeri con la virgola sono arrotondati, NaN e infiniti scartati."""
    if profondita > PROFONDITA_MAX or valore is None:
        return None
    if isinstance(valore, int):  # anche i bool
        return valore
    if isinstance(valore, float):
        return round(valore, DECIMALI) if math.isfinite(valore) else None
    if isinstance(valore, str):
        return valore if chiave in CHIAVI_CON_TESTO and CODICE.fullmatch(valore) else None
    if isinstance(valore, list):
        puliti = (solo_dati(elemento, chiave, profondita + 1) for elemento in valore[:ELEMENTI_LISTA_MAX])
        return [elemento for elemento in puliti if elemento is not None]
    if isinstance(valore, dict):
        pulito = {}
        for chiave_figlia, figlio in list(valore.items())[:MAX_CHIAVI_DICT]:
            if isinstance(chiave_figlia, str) and CODICE.fullmatch(chiave_figlia):
                figlio = solo_dati(figlio, chiave_figlia, profondita + 1)
                if figlio is not None:
                    pulito[chiave_figlia] = figlio
        return pulito
    return None


def _premio_massimo(listino: dict, canale: str) -> float:
    """Il premio più alto (€/kWh) del listino su un canale ("immissione" o "prelievo"); 0 se non ci sono voci."""
    premi = []
    for categoria in CATEGORIE:
        premi.extend(numero(premio) for premio in come_lista(come_dict(listino.get(categoria)).get(canale)))
    return max(premi or [0.0])


def _altre_cer(obs: dict, cer: dict) -> list[dict]:
    """Per ogni concorrente: membri, fiducia e premio massimo del listino sui due canali."""
    altre = []
    for concorrente in come_lista(come_dict(obs.get("market")).get("cers"))[:ALTRE_CER_MAX]:
        concorrente = come_dict(concorrente)
        if concorrente.get("id") == cer.get("id"):
            continue
        listino = come_dict(concorrente.get("listino"))
        altre.append({
            "id": concorrente.get("id"), "membri": concorrente.get("members"), "fiducia": concorrente.get("fiducia"),
            "immissione_max": _premio_massimo(listino, "immissione"),
            "prelievo_max": _premio_massimo(listino, "prelievo"),
        })
    return altre


def riassumi(obs: dict, ctx: dict | None = None) -> dict:
    """Riassunto già calcolato dal codice (strategia.decide deve essere girata su questa osservazione):
    numeri e codici, mai i testi liberi né le serie grezze.

    È il messaggio che il modello riceve: le chiavi sono lunghe apposta, perché le legge lui."""
    cer = come_dict(obs.get("cer"))
    info = come_dict(strategia.memoria.get("info"))
    membri = [membro for membro in come_lista(cer.get("members")) if isinstance(membro, dict)]
    da_inizio_anno = come_dict(cer.get("year_to_date"))
    ultimo_turno = come_dict(cer.get("last_tick"))
    altre = _altre_cer(obs, cer)
    offerte = come_dict(info.get("offerte"))
    return solo_dati({
        "turno": obs.get("tick"),
        "turni_totali": obs.get("n_ticks"),
        "cassa_eur": numero(cer.get("cash_cents"), -math.inf) / 100,
        "debito_eur": numero(cer.get("debt_cents")) / 100,
        "fido_eur": come_dict(obs.get("limits")).get("fido_eur"),
        "budget_disponibile_eur": round(disponibile(obs, ctx), 2),
        "sociale_minimo_eur": round(sociale_minimo(obs), 2),
        "da_inizio_anno": {voce: da_inizio_anno.get(voce) for voce in VOCI_DA_INIZIO_ANNO},
        "membri_per_tipo": dict(Counter(str(membro.get("type")) for membro in membri)),
        "kwp_totali": round(sum(numero(membro.get("kwp"), 0, KWP_MAX_PER_MEMBRO) for membro in membri), 1),
        "usciti_ultimo_turno": len(come_lista(ultimo_turno.get("usciti"))),
        "entrati_ultimo_turno": len(come_lista(ultimo_turno.get("entrati"))),
        "tariffa_eur_kwh": info.get("tariffa"),
        "quota_condivisa_marginale_immissione_per_fascia": info.get("m_imm"),
        "quota_condivisa_marginale_prelievo_per_fascia": info.get("m_pre"),
        "fase_consumatori_attiva": info.get("fase2"),
        "entrata_attesa_turno_eur": info.get("entrata_attesa"),
        "costo_listino_atteso_turno_eur": info.get("costo_listino"),
        "membri_a_rischio_uscita": len(come_lista(info.get("a_rischio"))),
        "k_immissione": info.get("k_imm"),
        "offerte_proposte": len(come_lista(offerte.get("scelti"))),
        "candidati_utili": offerte.get("valutati"),
        "altre_cer": altre,
        "parametri_attuali": info.get("parametri"),
    })


async def _chiedi(testo: str, add_usage: Callable | None) -> dict:
    """Una chiamata all'agente ADK (un modello solo): ritorna i parametri della strategia già ripuliti.
    Solleva se la risposta non contiene un oggetto JSON."""
    global _runner
    if _runner is None:
        _runner = InMemoryRunner(agent=root_agent, app_name=APP)
    sessione = await _runner.session_service.create_session(app_name=APP, user_id=UTENTE)
    messaggio = types.Content(role="user", parts=[types.Part(text=testo)])
    risposta = ""
    async for evento in _runner.run_async(user_id=UTENTE, session_id=sessione.id, new_message=messaggio):
        consumo = getattr(evento, "usage_metadata", None)
        if consumo and add_usage:  # obbligatorio per la regia
            add_usage(consumo.prompt_token_count or 0, consumo.candidates_token_count or 0, 1, MODELLO)
        if evento.is_final_response() and evento.content and evento.content.parts:
            risposta = evento.content.parts[0].text or ""
    # solo i parametri noti, già ripuliti; la motivazione resta solo per il log
    return gara.PARAMETRI.analizza(gara.oggetto_json(risposta))


async def a_cascata(testo: str, timeout_s: float, add_usage: Callable | None = None, compito=None) -> dict:
    """Catena di ripiego dell'LLM, tutta dentro timeout_s:
    1. gara fra le chiavi e i modelli configurati (o ADK con un modello solo) in GEMINI_QUOTA_PRIMO del tempo;
    2. se non risponde o dà errore e resta almeno GEMINI_RIPIEGO_MIN_S: i modelli più veloci al livello base;
    3. altrimenti solleva e il chiamante decide in codice (turno.py: parametri dell'ultima risposta o base).

    `compito` (gara.Compito) dice cosa chiedere al modello; None = i parametri della strategia."""
    inizio = time.monotonic()
    lista = gara.candidati()
    if compito is not None and not lista:
        raise RuntimeError("lo stratega richiede GEMINI_CANDIDATI (il percorso ADK ha uno schema fisso)")
    quota_primo = min(QUOTA_PRIMO_MASSIMA,
                      max(QUOTA_PRIMO_MINIMA, numero_da_env("GEMINI_QUOTA_PRIMO", QUOTA_PRIMO_TENTATIVO)))
    tempo_primo_s = max(PRIMO_TENTATIVO_MINIMO_S, timeout_s * quota_primo)
    try:
        if lista:  # più chiavi/modelli in parallelo: vince il primo entro GEMINI_FINESTRA_S
            return await gara.proponi_gara(testo, tempo_primo_s, add_usage, lista, compito=compito)
        return await asyncio.wait_for(_chiedi(testo, add_usage), tempo_primo_s)
    except Exception as errore:  # noqa: BLE001  (timeout, 429, 503, schema: si prova il modello più veloce)
        tempo_rimasto_s = timeout_s - (time.monotonic() - inizio) - MARGINE_PRIMA_DEL_RIPIEGO_S
        if not lista or tempo_rimasto_s < numero_da_env("GEMINI_RIPIEGO_MIN_S", RIPIEGO_MINIMO_S):
            raise
        log.warning("LLM: primo tentativo fallito (%r), ripiego sul modello più veloce per %.1fs",
                    errore, tempo_rimasto_s)
        return await gara.ripiego(testo, tempo_rimasto_s, add_usage, lista, compito=compito)


async def proponi(obs: dict, timeout_s: float, add_usage: Callable | None = None) -> dict:
    """Parametri della strategia proposti da Gemini per questo turno, già ripuliti, più `motivazione` (e `_fonte`
    quando ha risposto la gara fra modelli). Solleva se nessuno risponde entro timeout_s: il chiamante resta
    sulla strategia in codice."""
    testo = json.dumps(riassumi(obs), ensure_ascii=False)
    return await a_cascata(testo, timeout_s, add_usage)
