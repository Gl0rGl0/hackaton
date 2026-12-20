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
import math
import os
import re
import time
from dataclasses import dataclass
from typing import Callable, Iterable

from google import genai
from google.genai import types

from cer import strategia

from . import numero_da_env
from .agente_adk import ISTRUZIONI, RAGIONAMENTO, Parametri

log = logging.getLogger("gara")
_client: dict[str, genai.Client] = {}  # un client per candidato (nome e modo), creato alla prima chiamata

# Livelli di ragionamento, dal più basso al più alto: la posizione è il "rango" con cui la gara li confronta
LIVELLI = ("minimal", "low", "medium", "high")
LIVELLO_BASE_PREDEFINITO = "low"    # se GEMINI_RAGIONAMENTO è vuoto o non è un livello noto
LIVELLO_MAX_PREDEFINITO = "high"    # se GEMINI_LIVELLO_MAX manca o non è un livello noto
# Secondi, p90 misurato il 19/12/2026 (6 giri per livello, riassunto vero dei turni 0, 5 e 12 della manche 1,
# i 5 candidati in parallelo come in gara), arrotondato per eccesso. Code lunghe viste: 3.8-flash high fino
# a 50 s, low fino a 22 s; le copre la riserva al livello base. Un modello assente qui resta al livello base.
LATENZE_P90: dict[str, dict[str, float]] = {
    # 20/12, chiave 5 (Developer API), schema dello stratega, 6 giri per livello: media/massimo low 1,0/1,0,
    # medium 2,2/3,0, high 3,5/6,2 (gemini-4-helium); low 1,8/2,8, medium 3,0/4,0, high 3,5/4,2 (gemini-helium)
    "gemini-4-helium": {"low": 1.5, "medium": 3.5, "high": 6.5},
    "gemini-helium": {"low": 3.0, "medium": 4.5, "high": 5.0},
    "gemini-3.5-flash-lite": {"low": 1.5, "medium": 3.5, "high": 6.0},
    "gemini-3.5-flash": {"low": 2.0, "medium": 8.0, "high": 8.0},
    "gemini-3.8-flash": {"low": 5.5, "medium": 10.0, "high": 20.0},
}
LATENZA_IGNOTA_S = 99.0             # un modello senza misura va in fondo quando si cercano i più veloci

FINESTRA_PREDEFINITA_S = 4.0        # GEMINI_FINESTRA_S, secondi
FINESTRA_MINIMA_S = 0.5             # sotto non si scende, qualunque cosa dica il .env
RISERVA_PREDEFINITA = 2             # GEMINI_RISERVA_N, candidati
MAX_TOKEN_PREDEFINITO = 16384       # GEMINI_MAX_TOKEN, token in uscita (ragionamento compreso)
CANDIDATI_DEL_RIPIEGO = 2           # quanti modelli veloci prova il ripiego
VALORI_ACCESO = ("1", "true", "si", "sì")   # come si accende GEMINI_LIVELLO_ADATTIVO
MOTIVAZIONE_MAX_CARATTERI = 300     # come nello schema della risposta
ERRORE_MAX_CARATTERI = 120          # di ogni errore si tiene l'inizio, per il messaggio finale


@dataclass(frozen=True)
class Compito:
    """Cosa si chiede al modello: istruzioni di sistema, schema chiuso della risposta e funzione che la ripulisce
    (dal JSON grezzo a un dizionario di valori noti; solleva se la risposta non serve)."""
    istruzioni: str
    schema: object
    analizza: Callable[[dict], dict]


def motivazione(grezzo: dict) -> str:
    """La motivazione scritta dal modello, tagliata: resta solo per il log e per il diario."""
    return str(grezzo.get("motivazione", ""))[:MOTIVAZIONE_MAX_CARATTERI]


def _parametri(grezzo: dict) -> dict:
    """Dalla risposta grezza ai soli parametri noti della strategia, già riportati nei loro intervalli."""
    parametri = strategia.parametri(grezzo)
    parametri["motivazione"] = motivazione(grezzo)
    return parametri


# Il compito di sempre: scegliere i parametri della strategia (lo stratega della finale ne ha uno suo)
PARAMETRI = Compito(ISTRUZIONI, Parametri, _parametri)


@dataclass(frozen=True)
class Candidato:
    """Una coppia chiave+modello che partecipa alla gara."""
    nome: str        # etichetta nostra, finisce nei log e in `_fonte`
    vertex: bool     # True = Vertex AI, False = API con chiave
    modello: str
    chiave: str      # la chiave vera, letta dalla variabile d'ambiente indicata in GEMINI_CANDIDATI


def candidati() -> list[Candidato]:
    """I candidati di GEMINI_CANDIDATI (`nome:modo:modello:VARIABILE_CON_LA_CHIAVE`, separati da virgole).
    Le voci scritte male si ignorano; quelle con la variabile della chiave vuota si saltano con un avviso."""
    elenco = []
    for voce in os.environ.get("GEMINI_CANDIDATI", "").split(","):
        parti = [parte.strip() for parte in voce.split(":")]
        if len(parti) != 4 or not all(parti):
            continue
        nome, modo, modello, variabile_chiave = parti
        chiave = os.environ.get(variabile_chiave, "")
        if not chiave:
            log.warning("candidato %s: variabile %s vuota, lo salto", nome, variabile_chiave)
            continue
        elenco.append(Candidato(nome, modo.lower() == "vertex", modello, chiave))
    return elenco


def finestra_s() -> float:
    """Secondi concessi alla gara (GEMINI_FINESTRA_S)."""
    return max(FINESTRA_MINIMA_S, numero_da_env("GEMINI_FINESTRA_S", FINESTRA_PREDEFINITA_S))


def adattivo() -> bool:
    """True se il ragionamento adattivo è acceso (GEMINI_LIVELLO_ADATTIVO)."""
    return os.environ.get("GEMINI_LIVELLO_ADATTIVO", "0").strip().lower() in VALORI_ACCESO


def livello_base() -> str:
    """Il livello di ragionamento di GEMINI_RAGIONAMENTO, quello di tutte le chiamate senza l'adattivo."""
    livello = (RAGIONAMENTO or LIVELLO_BASE_PREDEFINITO).strip().lower()
    return livello if livello in LIVELLI else LIVELLO_BASE_PREDEFINITO


def latenze() -> dict[str, dict[str, float]]:
    """Secondi p90 per modello e livello: la tabella LATENZE_P90 con sopra le voci di GEMINI_LATENZE (JSON).
    Se GEMINI_LATENZE non è un JSON valido resta la tabella in codice."""
    tabella = {modello: dict(per_livello) for modello, per_livello in LATENZE_P90.items()}
    grezzo = os.environ.get("GEMINI_LATENZE", "").strip()
    if not grezzo:
        return tabella
    try:
        aggiunte = json.loads(grezzo)
        for modello, per_livello in (aggiunte.items() if isinstance(aggiunte, dict) else []):
            if not isinstance(per_livello, dict):
                continue
            secondi_validi = {str(livello).lower(): float(secondi) for livello, secondi in per_livello.items()
                              if isinstance(secondi, (int, float)) and not isinstance(secondi, bool)
                              and math.isfinite(secondi) and secondi > 0}
            tabella.setdefault(str(modello), {}).update(secondi_validi)
    except (ValueError, TypeError):
        log.warning("GEMINI_LATENZE non è un JSON valido, uso la tabella in codice")
    return tabella


def scegli_livello(modello: str, finestra: float, tabella: dict | None = None) -> str:
    """Il livello più alto (fino a GEMINI_LIVELLO_MAX) la cui latenza p90 sta nella finestra; altrimenti il base.
    `finestra` è in secondi, `tabella` è quella di latenze() (se manca la si calcola qui)."""
    base = livello_base()
    if not adattivo():
        return base
    tabella = latenze() if tabella is None else tabella
    massimo = os.environ.get("GEMINI_LIVELLO_MAX", LIVELLO_MAX_PREDEFINITO).strip().lower()
    massimo = massimo if massimo in LIVELLI else LIVELLO_MAX_PREDEFINITO
    latenze_del_modello = tabella.get(modello, {})
    bi, mi = LIVELLI.index(base), LIVELLI.index(massimo)
    if mi < bi:
        return massimo
    livelli_sopra_il_base = LIVELLI[bi + 1: mi + 1]
    scelto = base
    for livello in livelli_sopra_il_base:
        secondi_p90 = latenze_del_modello.get(livello)
        if secondi_p90 is not None and secondi_p90 <= finestra:
            scelto = livello
    return scelto


def _piu_veloci(lista: Iterable[Candidato], quanti: int, tabella: dict, livello: str) -> list[Candidato]:
    """I `quanti` candidati con la latenza misurata più bassa a quel livello (a parità resta l'ordine della lista)."""
    def latenza_s(candidato: Candidato) -> float:
        return tabella.get(candidato.modello, {}).get(livello, LATENZA_IGNOTA_S)
    return sorted(lista, key=latenza_s)[:quanti]


def piano(lista: list[Candidato], finestra: float) -> list[tuple[Candidato, str]]:
    """Le chiamate da lanciare: (candidato, livello). Più la riserva al livello base, se serve."""
    base = livello_base()
    tabella = latenze()
    chiamate = [(candidato, scegli_livello(candidato.modello, finestra, tabella)) for candidato in lista]
    alzati = [candidato for candidato, livello in chiamate if LIVELLI.index(livello) > LIVELLI.index(base)]
    riserva = max(0, int(numero_da_env("GEMINI_RISERVA_N", RISERVA_PREDEFINITA)))
    if alzati and riserva:
        # i più veloci al livello base fanno da riserva
        chiamate += [(candidato, base) for candidato in _piu_veloci(alzati, riserva, tabella, base)]
    return chiamate


def _cliente(candidato: Candidato) -> genai.Client:
    """Il client del candidato, creato alla prima chiamata e poi riusato."""
    chiave_del_client = f"{candidato.nome}:{candidato.vertex}:{hash(candidato.chiave)}"
    if chiave_del_client not in _client:
        _client[chiave_del_client] = genai.Client(vertexai=bool(candidato.vertex), api_key=candidato.chiave)
    return _client[chiave_del_client]


def _config(livello: str | None = None, compito: Compito | None = None) -> types.GenerateContentConfig:
    """Configurazione della chiamata: istruzioni e schema del compito, livello di ragionamento, tetto dei token."""
    compito = compito or PARAMETRI
    opzioni = {}
    livello = livello or (RAGIONAMENTO or None)
    if livello:
        opzioni["thinking_config"] = types.ThinkingConfig(thinking_level=livello)
    max_token = int(numero_da_env("GEMINI_MAX_TOKEN", MAX_TOKEN_PREDEFINITO))
    if max_token > 0:  # comprende i token di ragionamento: troppo basso tronca la risposta
        opzioni["max_output_tokens"] = max_token
    return types.GenerateContentConfig(system_instruction=compito.istruzioni, response_mime_type="application/json",
                                       response_schema=compito.schema, **opzioni)


def oggetto_json(risposta: str) -> dict:
    """L'oggetto JSON nella risposta del modello, anche se attorno c'è altro testo.
    Solleva se non c'è un JSON valido o se non è un oggetto."""
    trovato = re.search(r"\{.*\}", risposta, re.S)
    grezzo = json.loads(trovato.group(0) if trovato else risposta)
    if not isinstance(grezzo, dict):
        raise ValueError("risposta non è un oggetto")
    return grezzo


async def _una(candidato: Candidato, testo: str, add_usage: Callable | None, livello: str | None = None,
               compito: Compito | None = None) -> dict:
    """Una chiamata a un candidato: ritorna la risposta ripulita dal compito, con `_fonte` (chi ha risposto, a
    che livello, in quanti secondi). Solleva per errori di rete, di quota o di schema."""
    inizio = time.monotonic()
    risposta = await _cliente(candidato).aio.models.generate_content(model=candidato.modello, contents=testo,
                                                                     config=_config(livello, compito))
    consumo = getattr(risposta, "usage_metadata", None)
    if consumo and add_usage:  # obbligatorio per la regia: anche le risposte arrivate e scartate
        token_uscita = (consumo.candidates_token_count or 0) + (getattr(consumo, "thoughts_token_count", None) or 0)
        add_usage(consumo.prompt_token_count or 0, token_uscita, 1, candidato.modello)
    grezzo = oggetto_json(risposta.text or "")
    pulita = (compito or PARAMETRI).analizza(grezzo)
    secondi = time.monotonic() - inizio
    pulita["_fonte"] = f"{candidato.nome}/{candidato.modello}/{livello or RAGIONAMENTO} {secondi:.1f}s"
    return pulita


def _cancella_in_corso(chiamate: Iterable[asyncio.Task]) -> None:
    """Cancella le chiamate non ancora finite: una volta scelta la risposta (o scaduto il tempo) non servono."""
    for chiamata in chiamate:
        if not chiamata.done():
            chiamata.cancel()


def _lancia(da_lanciare: list[tuple[Candidato, str]], testo: str, add_usage: Callable | None,
            compito: Compito | None) -> dict[asyncio.Task, int]:
    """Fa partire tutte le chiamate del piano. Ritorna, per ogni chiamata in volo, il rango del suo livello
    (la posizione in LIVELLI: più alto = più ragionamento)."""
    rango_del_livello = {livello: rango for rango, livello in enumerate(LIVELLI)}
    rango_della_chiamata = {}
    for candidato, livello in da_lanciare:
        chiamata = asyncio.create_task(_una(candidato, testo, add_usage, livello, compito=compito))
        rango_della_chiamata[chiamata] = rango_del_livello.get(livello, 0)
    return rango_della_chiamata


async def proponi_gara(testo: str, timeout_s: float, add_usage: Callable | None = None,
                       lista: list[Candidato] | None = None, compito: Compito | None = None) -> dict:
    """Lancia insieme tutte le chiamate del piano e ritorna la risposta valida di livello più alto arrivata
    entro la finestra (il minimo fra GEMINI_FINESTRA_S e timeout_s).

    Non aspetta oltre il necessario: appena la migliore risposta arrivata ha un livello che nessuna chiamata
    ancora in corsa può superare, torna subito. Solleva TimeoutError se a fine finestra non è arrivato nulla,
    RuntimeError se tutte le chiamate sono fallite. In ogni caso cancella le chiamate rimaste."""
    lista = candidati() if lista is None else lista
    if not lista:
        raise RuntimeError("nessun candidato Gemini configurato")
    finestra = min(finestra_s(), timeout_s)
    da_lanciare = piano(lista, finestra)
    rango_della_chiamata = _lancia(da_lanciare, testo, add_usage, compito)
    if len(da_lanciare) != len(lista) or any(livello != livello_base() for _, livello in da_lanciare):
        log.info("gara in %.1fs: %s", finestra,
                 ", ".join(f"{candidato.nome}/{livello}" for candidato, livello in da_lanciare))
    errori: list[str] = []
    rango_migliore: int | None = None   # None finché non arriva una risposta valida
    risposta_migliore: dict | None = None
    in_corsa = set(rango_della_chiamata)
    scadenza = time.monotonic() + finestra
    try:
        while in_corsa:
            # basta aspettare se nessuna chiamata ancora in corsa può dare un livello più alto della migliore
            rango_piu_alto_in_corsa = max(rango_della_chiamata[chiamata] for chiamata in in_corsa)
            if rango_migliore is not None and rango_migliore >= rango_piu_alto_in_corsa:
                break
            tempo_rimasto_s = scadenza - time.monotonic()
            if tempo_rimasto_s <= 0:
                break
            finite, in_corsa = await asyncio.wait(in_corsa, timeout=tempo_rimasto_s,
                                                  return_when=asyncio.FIRST_COMPLETED)
            for chiamata in sorted(finite, key=lambda finita: -rango_della_chiamata[finita]):
                try:
                    risposta = chiamata.result()
                except Exception as errore:  # noqa: BLE001  (403, 429, 503, schema...: aspetto gli altri)
                    errori.append(repr(errore)[:ERRORE_MAX_CARATTERI])
                    continue
                if rango_migliore is None or rango_della_chiamata[chiamata] > rango_migliore:
                    rango_migliore, risposta_migliore = rango_della_chiamata[chiamata], risposta
        if rango_migliore is not None:
            return risposta_migliore
        if in_corsa:
            raise asyncio.TimeoutError(f"nessuna risposta entro {finestra:.1f}s; errori: {errori}")
        raise RuntimeError(f"tutti i candidati falliti: {errori}")
    finally:
        pending = [c for c in rango_della_chiamata if not c.done()]
        for c in pending:
            c.cancel()
        if pending:
            await asyncio.gather(*pending, return_exceptions=True)


async def ripiego(testo: str, timeout_s: float, add_usage: Callable | None = None,
                  lista: list[Candidato] | None = None, quanti: int = CANDIDATI_DEL_RIPIEGO,
                  compito: Compito | None = None) -> dict:
    """Secondo tentativo dopo una gara fallita o scaduta: i modelli più veloci (latenza misurata al livello base),
    al livello base, su chiavi diverse. Vince la prima risposta valida entro timeout_s; altrimenti solleva e
    decide il codice."""
    lista = candidati() if lista is None else lista
    if not lista or timeout_s <= 0:
        raise RuntimeError("nessun ripiego possibile")
    base = livello_base()
    veloci = _piu_veloci(lista, max(1, quanti), latenze(), base)
    chiamate = [asyncio.create_task(_una(candidato, testo, add_usage, base, compito=compito)) for candidato in veloci]
    errori: list[str] = []
    scadenza = time.monotonic() + timeout_s
    try:
        in_corsa = set(chiamate)
        while in_corsa:
            tempo_rimasto_s = scadenza - time.monotonic()
            if tempo_rimasto_s <= 0:
                break
            finite, in_corsa = await asyncio.wait(in_corsa, timeout=tempo_rimasto_s,
                                                  return_when=asyncio.FIRST_COMPLETED)
            for chiamata in finite:
                try:
                    risposta = chiamata.result()
                except Exception as errore:  # noqa: BLE001
                    errori.append(repr(errore)[:ERRORE_MAX_CARATTERI])
                    continue
                risposta["_fonte"] = "ripiego " + str(risposta.get("_fonte", ""))
                return risposta
        raise asyncio.TimeoutError(f"ripiego senza risposta in {timeout_s:.1f}s; errori: {errori}")
    finally:
        _cancella_in_corso(chiamate)
