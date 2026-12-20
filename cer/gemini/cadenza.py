"""Quando chiamare Gemini. Non serve a ogni turno: la strategia in codice decide sempre, Gemini corregge
i suoi parametri al primo turno, ogni LLM_OGNI turni e quando succede qualcosa che il codice da solo
legge male. Tra una chiamata e l'altra si riusano i parametri dell'ultima risposta.

Variabili (.env, tutte facoltative):
    LLM_OGNI=3               turni fra una chiamata programmata e la successiva
    LLM_USCITI=4             membri usciti nell'ultimo turno che fanno scattare la chiamata
    LLM_USCITI_QUOTA=0.08    ...oppure questa quota dei membri
    LLM_CASSA_EUR=1500       budget disponibile (cassa + fido - riserva) sotto cui chiamare
    LLM_LISTINO_DELTA=0.02   variazione del premio massimo di un concorrente (€/kWh) che fa scattare
    LLM_ULTIMI=2             ultimi turni della manche: chiamata sempre
Solo dati numerici: i testi liberi (avvisi, note, motivi) non fanno mai scattare nulla.
"""
from __future__ import annotations

import json

from cer.cassa.disponibile import disponibile
from cer.comuni import CATEGORIE, come_dict, come_lista, numero

from . import numero_da_env

# Valori usati quando la variabile del .env manca (vedi il docstring del modulo)
TURNI_FRA_CHIAMATE = 3              # LLM_OGNI, turni
ULTIMI_TURNI_SEMPRE = 2             # LLM_ULTIMI, turni
USCITI_CHE_FANNO_SCATTARE = 4       # LLM_USCITI, membri
QUOTA_USCITI_CHE_FA_SCATTARE = 0.08  # LLM_USCITI_QUOTA, usciti sui membri che c'erano prima delle uscite
CASSA_MINIMA_EUR = 1500             # LLM_CASSA_EUR, budget disponibile in euro
VARIAZIONE_LISTINO_EUR_KWH = 0.02   # LLM_LISTINO_DELTA, €/kWh sul premio massimo di un concorrente

CANALI = ("immissione", "prelievo")
# di un evento previsto si guardano solo i numeri e queste chiavi (tipo e date): mai il testo libero
CHIAVI_EVENTO = ("tipo", "type", "giorno", "inizio", "fine", "da", "a")
FIRMA_EVENTI_MAX_CARATTERI = 2000

_stato: dict = {}  # per manche: ultimo turno chiamato, ultimi parametri, listini e eventi visti


def _premio_massimo(listino: dict) -> float:
    """Il premio più alto (€/kWh) fra tutte le voci del listino; 0 se il listino è vuoto."""
    premi = []
    for categoria in CATEGORIE:
        voci = come_dict(listino.get(categoria))
        for canale in CANALI:
            premi.extend(numero(premio) for premio in come_lista(voci.get(canale)))
    return max(premi or [0.0])


def _premi_concorrenti(obs: dict) -> dict[str, float]:
    """Per ogni altra CER del mercato (per id) il premio massimo del suo listino, in €/kWh."""
    nostro_id = come_dict(obs.get("cer")).get("id")
    premi_massimi = {}
    for concorrente in come_lista(come_dict(obs.get("market")).get("cers")):
        concorrente = come_dict(concorrente)
        if concorrente.get("id") is None or concorrente.get("id") == nostro_id:
            continue
        premi_massimi[str(concorrente.get("id"))] = _premio_massimo(come_dict(concorrente.get("listino")))
    return premi_massimi


def _firma_eventi(obs: dict) -> str:
    """Firma degli eventi previsti: tipo e date, niente testo."""
    firme = []
    for evento in come_lista(come_dict(obs.get("forecast")).get("eventi")):
        if isinstance(evento, dict):
            firme.append({chiave: valore for chiave, valore in evento.items()
                          if isinstance(valore, (int, float)) or chiave in CHIAVI_EVENTO})
        else:
            firme.append(type(evento).__name__)
    try:
        return json.dumps(firme, sort_keys=True, default=str)[:FIRMA_EVENTI_MAX_CARATTERI]
    except (TypeError, ValueError):
        return ""


def _troppi_usciti(usciti: int, membri: int) -> bool:
    """True se nell'ultimo turno sono usciti troppi membri: in numero (LLM_USCITI) oppure in quota di quelli che
    c'erano prima delle uscite (LLM_USCITI_QUOTA)."""
    if usciti >= numero_da_env("LLM_USCITI", USCITI_CHE_FANNO_SCATTARE):
        return True
    if not membri:
        return False
    quota_usciti = usciti / (membri + usciti)
    return quota_usciti >= numero_da_env("LLM_USCITI_QUOTA", QUOTA_USCITI_CHE_FA_SCATTARE)


def _variazione_massima(premi: dict[str, float], premi_prima: dict[str, float]) -> float:
    """La variazione più grande (€/kWh, in valore assoluto) del premio massimo di un concorrente rispetto al
    turno prima. Un concorrente nuovo non conta."""
    variazioni = (abs(premio - premi_prima.get(concorrente, premio)) for concorrente, premio in premi.items())
    return max(variazioni, default=0.0)


def motivo_chiamata(obs: dict, ctx: dict | None = None) -> str | None:
    """Il motivo per chiamare Gemini in questo turno, oppure None (si riusano i parametri precedenti).

    I controlli sono in quest'ordine e vale il primo che scatta: primo turno, ultimi turni, cadenza, uscite,
    cassa, listino di un concorrente, nuovi eventi previsti. I premi dei concorrenti, gli eventi e lo stato del
    freno vengono salvati come pendenti e confermati da ricorda()."""
    stato = _stato.setdefault(str(obs.get("match_id")), {})
    tick = int(numero(obs.get("tick")))
    turni_totali = int(numero(obs.get("n_ticks") or come_dict(come_dict(ctx).get("match_start")).get("n_ticks")))
    cer = come_dict(obs.get("cer"))
    premi, eventi = _premi_concorrenti(obs), _firma_eventi(obs)
    premi_prima, eventi_prima = stato.get("premi"), stato.get("eventi")
    stato["premi_pendente"], stato["eventi_pendente"] = premi, eventi

    ultimo_tick_chiamato = stato.get("ultimo_tick")
    if ultimo_tick_chiamato is None or "parametri" not in stato:
        return "primo turno"
    if turni_totali and tick >= turni_totali - int(numero_da_env("LLM_ULTIMI", ULTIMI_TURNI_SEMPRE)):
        return "ultimi turni"
    if tick - ultimo_tick_chiamato >= int(numero_da_env("LLM_OGNI", TURNI_FRA_CHIAMATE)):
        return "cadenza"
    usciti = len(come_lista(come_dict(cer.get("last_tick")).get("usciti")))
    membri = len(come_lista(cer.get("members")))
    if _troppi_usciti(usciti, membri):
        return f"usciti {usciti}"
    from cer import config
    if config.da_contesto(ctx).finale:
        from cer.cassa import fido
        from cer.cassa.comune import cassa_eur, fido_eur
        frenato = fido.freno(obs, ctx)
        frenato_prima = stato.get("frenato")
        stato["frenato_pendente"] = frenato
        if frenato:
            if frenato_prima is False:
                return "freno attivato"
        elif cassa_eur(obs) + fido_eur(obs, ctx) < numero_da_env("LLM_CASSA_EUR", CASSA_MINIMA_EUR):
            return "cassa vicina al fido"
    elif disponibile(obs, ctx) < numero_da_env("LLM_CASSA_EUR", CASSA_MINIMA_EUR):
        return "cassa vicina al fido"
    if premi_prima is not None:
        if set(premi) != set(premi_prima):
            return "concorrenti cambiati"
        variazione = _variazione_massima(premi, premi_prima)
        if variazione >= numero_da_env("LLM_LISTINO_DELTA", VARIAZIONE_LISTINO_EUR_KWH):
            return f"concorrente ha cambiato listino ({variazione:+.3f})"
    if eventi_prima is not None and eventi and eventi != eventi_prima and eventi != "[]":
        return "nuovi eventi previsti"
    return None


def ricorda(obs: dict, parametri: dict) -> None:
    """Segna che in questo turno Gemini ha risposto e tiene i suoi parametri per i turni di riuso.
    Le chiavi di servizio (quelle che iniziano con `_`, come `_fonte`) non si tengono."""
    stato = _stato.setdefault(str(obs.get("match_id")), {})
    stato["ultimo_tick"] = int(numero(obs.get("tick")))
    stato["parametri"] = {chiave: valore for chiave, valore in parametri.items() if not str(chiave).startswith("_")}
    for k in ("premi", "eventi", "frenato"):
        kp = f"{k}_pendente"
        if kp in stato:
            stato[k] = stato.pop(kp)


def ultimi_parametri(obs: dict) -> dict | None:
    """I parametri dell'ultima risposta di Gemini in questa manche, None se non ha ancora risposto."""
    return _stato.get(str(obs.get("match_id")), {}).get("parametri")
