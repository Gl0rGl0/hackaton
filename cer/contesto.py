"""Contesto del turno per la manche 2: lo prepara l'Agente (cer/turno.py, e prova_locale) prima di
strategia.decide.

ctx è un dict con queste chiavi (tutte facoltative tranne cfg):
  cfg          config.Config con interruttori e valori
  match_start  messaggio match_start (limiti, calendario, n_ticks, tick_days, cer_id) o None
  stato        memoria della partita in corso, la stessa a ogni turno (vedi stato_partita)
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
  errori       testi degli errori dei moduli caduti mentre si preparava il contesto
Le lettere fra parentesi sono i pacchetti del piano della manche 2 (vedi cer/config.py).
Con ctx=None o cfg tutto spento la strategia si comporta come al tag manche-1.

Ogni pezzo è protetto: se un modulo solleva, il contesto resta senza quel pezzo e l'errore va in ctx["errori"].
"""
from __future__ import annotations

import logging

from cer import config

log = logging.getLogger("contesto")

# Lunghezza massima del testo di un errore salvato in ctx["errori"] (poi finisce nel diario).
ERRORE_MAX_CARATTERI = 200

_stato: dict = {}  # per match: storia, ultimo semaforo, memoria dei moduli


def azzera() -> None:
    """Dimentica la memoria della partita (per i test e per i replay, che rigiocano più partite di fila)."""
    _stato.clear()


def stato_partita() -> dict:
    """Memoria della partita in corso (la stessa che i moduli trovano in ctx["stato"])."""
    return _stato


def _protetto(ctx: dict, nome: str, funzione, *argomenti):
    """Risultato di funzione(*argomenti); se solleva, None, e l'errore va nel log e in ctx["errori"]."""
    try:
        return funzione(*argomenti)
    except Exception as errore:  # noqa: BLE001  (un modulo rotto non deve far perdere il turno)
        log.exception("contesto: %s fallito", nome)
        ctx.setdefault("errori", []).append(f"{nome}: {errore!r}"[:ERRORE_MAX_CARATTERI])
        return None


def _ricomincia_se_cambia_partita(obs: dict) -> None:
    """Alla prima osservazione di una partita nuova la memoria si svuota e si lega al nuovo match_id."""
    match_id = obs.get("match_id") if isinstance(obs, dict) else None
    if _stato.get("match_id") != match_id:
        e_cartella = _stato.get("E_cartella")
        _stato.clear()
        _stato["match_id"] = match_id
        if e_cartella is not None:
            _stato["E_cartella"] = e_cartella


def _aggiungi_lettura(ctx: dict, obs: dict, cfg: config.Config) -> None:
    """Anomalie di lettura (se richiesta) e limiti del turno uniti a quelli di match_start."""
    from cer.osservazione import lettura
    if cfg.USA_LETTURA or cfg.finale:  # normalizza l'osservazione sul posto (l'originale è già salvata da agente.py)
        ctx["anomalie"] = _protetto(ctx, "lettura.controlla", lettura.controlla, obs, ctx) or []
    ctx["limiti"] = _protetto(ctx, "lettura.limiti", lettura.limiti, obs, ctx) or {}


def _aggiungi_storia(ctx: dict, obs: dict, cfg: config.Config) -> None:
    """Storia della partita (se USA_STORIA); apertura del mercato e fase si stimano comunque, se mancano."""
    if cfg.USA_STORIA:
        from cer.osservazione import storia
        _protetto(ctx, "storia.aggiorna", storia.aggiorna, obs, ctx)
    if not ctx.get("apertura"):
        from cer.osservazione import storia
        aperto = _protetto(ctx, "storia.mercato_aperto", storia.mercato_aperto, obs, ctx)
        ctx["apertura"] = {"aperto": bool(aperto)}
    if not ctx.get("fase"):
        from cer.osservazione import storia
        ctx["fase"] = _protetto(ctx, "storia.fase_da_calendario", storia.fase_da_calendario, obs, ctx)


def _aggiungi_meteo(ctx: dict, obs: dict, cfg: config.Config) -> None:
    """Riconoscimento del maltempo, se USA_METEO."""
    if cfg.USA_METEO:
        from cer.osservazione import meteo
        ctx["meteo"] = _protetto(ctx, "meteo.riconosci", meteo.riconosci, obs, ctx)


def _aggiungi_cassa(ctx: dict, obs: dict, cfg: config.Config) -> None:
    """Previsione dei saldi e semaforo di cassa, per i moduli che li usano (crisi, sociale, offerte sul valore)."""
    if cfg.USA_CRISI or cfg.USA_SOCIALE or cfg.USA_FURTO:
        from cer import cassa
        ctx["previsione"] = _protetto(ctx, "cassa.previsione", cassa.previsione, obs, ctx)
        ctx["semaforo"] = _protetto(ctx, "cassa.semaforo", cassa.semaforo, obs, ctx)


def prepara(obs: dict, match_start: dict | None = None, cfg: config.Config | None = None) -> dict:
    """Contesto del turno (le chiavi sono nella docstring del modulo). `cfg` mancante = config.C.

    Con la config tutta spenta ritorna solo cfg, match_start e stato. Altrimenti aggiunge i pezzi in
    quest'ordine, perché ognuno legge dal contesto quelli prima: lettura e limiti, storia, meteo, cassa."""
    cfg = cfg or config.C
    _ricomincia_se_cambia_partita(obs)
    ctx: dict = {"cfg": cfg, "match_start": match_start if isinstance(match_start, dict) else None,
                 "stato": _stato}
    if cfg.tutto_spento:
        return ctx

    _aggiungi_lettura(ctx, obs, cfg)
    _aggiungi_storia(ctx, obs, cfg)
    _aggiungi_meteo(ctx, obs, cfg)
    _aggiungi_cassa(ctx, obs, cfg)
    return ctx


def dopo_decisione(obs: dict, decisione: dict, ctx: dict | None) -> None:
    """Da chiamare dopo l'invio: la storia registra la decisione (offerte fatte, listino) per il turno dopo."""
    if not isinstance(ctx, dict) or not ctx.get("cfg") or not ctx["cfg"].USA_STORIA:
        return
    from cer.osservazione import storia
    _protetto(ctx, "storia.registra_decisione", storia.registra_decisione, obs, decisione, ctx)
