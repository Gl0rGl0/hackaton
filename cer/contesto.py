"""Contesto del turno per la manche 2: lo prepara agente.py (e prova_locale) prima di strategia.decide.

ctx è un dict con queste chiavi (tutte facoltative tranne cfg):
  cfg          config.Config con interruttori e valori
  match_start  messaggio match_start (limiti, calendario, n_ticks, tick_days, cer_id) o None
  limiti       limits del turno uniti a quelli di match_start (A5)
  storia       storia.Storia del match (E), se USA_STORIA
  registro     dict id -> record persona (E), se USA_STORIA
  fase         "preparazione" | "presa" | "tenuta" | "marketing" | "finale" (E, o stima da calendario)
  apertura     dict con "data" (data del vincolo iniziale) e "aperto" (bool) (E)
  segnali      dict S1..S5 -> {"valore", "allarme"} e "piano_b": lista di azioni attive (E)
  meteo        dict {"fattore", "maltempo", "p_maltempo", ...} (C), se USA_METEO
  previsione   dict della previsione dei saldi (B, cassa.previsione)
  semaforo     dict {"livello", "pavimento", "riserva", "tetto_premi", "budget_impegni", "sociale_ammesso"} (B)
  anomalie     lista di anomalie di lettura (A)
Con ctx=None o cfg tutto spento la strategia si comporta come al tag manche-1.

Ogni pezzo è protetto: se un modulo solleva, il contesto resta senza quel pezzo e l'errore va in ctx["errori"].
"""
from __future__ import annotations

import logging

from cer import config

log = logging.getLogger("contesto")

_stato: dict = {}  # per match: storia, ultimo semaforo, memoria dei moduli


def azzera() -> None:
    _stato.clear()


def stato_partita() -> dict:
    """Memoria della partita in corso (la stessa che i moduli trovano in ctx["stato"])."""
    return _stato


def _prova(ctx: dict, nome: str, fn, *args):
    try:
        return fn(*args)
    except Exception as e:  # noqa: BLE001  (un modulo rotto non deve far perdere il turno)
        log.exception("contesto: %s fallito", nome)
        ctx.setdefault("errori", []).append(f"{nome}: {e!r}"[:200])
        return None


def prepara(obs: dict, match_start: dict | None = None, cfg: config.Config | None = None) -> dict:
    cfg = cfg or config.C
    mid = obs.get("match_id") if isinstance(obs, dict) else None
    if _stato.get("match_id") != mid:
        _stato.clear()
        _stato["match_id"] = mid
    ctx: dict = {"cfg": cfg, "match_start": match_start if isinstance(match_start, dict) else None,
                 "stato": _stato}
    if cfg.tutto_spento:
        return ctx

    from cer.osservazione import lettura
    if cfg.USA_LETTURA or cfg.finale:  # normalizza l'osservazione sul posto (l'originale è già salvata da agente.py)
        ctx["anomalie"] = _prova(ctx, "lettura.controlla", lettura.controlla, obs, ctx) or []
    ctx["limiti"] = _prova(ctx, "lettura.limiti", lettura.limiti, obs, ctx) or {}

    if cfg.USA_STORIA:
        from cer.osservazione import storia
        _prova(ctx, "storia.aggiorna", storia.aggiorna, obs, ctx)
    if not ctx.get("apertura"):
        from cer.osservazione import storia
        ctx["apertura"] = {"aperto": bool(_prova(ctx, "storia.mercato_aperto", storia.mercato_aperto, obs, ctx))}
    if not ctx.get("fase"):
        from cer.osservazione import storia
        ctx["fase"] = _prova(ctx, "storia.fase_da_calendario", storia.fase_da_calendario, obs, ctx)

    if cfg.USA_METEO:
        from cer.osservazione import meteo
        ctx["meteo"] = _prova(ctx, "meteo.riconosci", meteo.riconosci, obs, ctx)

    if cfg.USA_CRISI or cfg.USA_SOCIALE or cfg.USA_FURTO:
        from cer import cassa
        ctx["previsione"] = _prova(ctx, "cassa.previsione", cassa.previsione, obs, ctx)
        ctx["semaforo"] = _prova(ctx, "cassa.semaforo", cassa.semaforo, obs, ctx)
    return ctx


def dopo_decisione(obs: dict, decisione: dict, ctx: dict | None) -> None:
    """Da chiamare dopo l'invio: la storia registra la decisione (offerte fatte, listino) per il turno dopo."""
    if not isinstance(ctx, dict) or not ctx.get("cfg") or not ctx["cfg"].USA_STORIA:
        return
    from cer.osservazione import storia
    _prova(ctx, "storia.registra_decisione", storia.registra_decisione, obs, decisione, ctx)
