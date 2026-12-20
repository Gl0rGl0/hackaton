"""Pacchetto D: campagne in sonda, scalate sulla conversione misurata (piano, D8-D9). Versione minima.

- Tipi solo da limits.tipi_candidato. Dal secondo turno (tick >= 1).
- Sonda: 2 tipi (quelli con più valore in avanti fra i liberi visibili), 40 contatti, puntata al minimo più il
  20% dell'intervallo.
- Misura: ingressi del tipo senza offerta nostra e senza CER di provenienza (last_tick.entrati, da == None)
  nel turno dopo la campagna, meno la media degli ingressi spontanei dei turni senza campagna di quel tipo.
  Costo per ingresso < 20 € + 30% del valore in avanti tipico: contatti raddoppiati; fino al doppio della
  soglia: dimezzati; oltre: tipo spento. Senza informazione si resta alla sonda.
- Guardrail: una per tipo, somma contatti entro max_contatti, spesa (contatti × puntata) entro
  CAMPAGNE_QUOTA_SPENDIBILE del budget, mai con cer.missed_ticks > 0, ferme con semaforo giallo o peggio,
  spente per tutta la partita dopo un rifiuto (segna_ack(ctx, False) o errori in last_tick dopo un invio).
Nessun testo libero viene letto (di last_tick.errori si guarda solo se è vuoto). Mai eccezioni.
"""
from __future__ import annotations

import logging

from cer.comuni import come_dict, come_lista, numero
from cer.offerte import valore

log = logging.getLogger("campagne")

CONTATTI_SONDA = 40
TIPI_SONDA = 2
CONTATTI_MIN = 10
PUNTATA_FRAZIONE = 0.2
SOGLIA_FISSA_EUR = 20.0
SOGLIA_QUOTA_VALORE = 0.3
PRUDENZA_PIANO_B = 0.5
_locale: dict = {}


def _stato(ctx: dict) -> dict:
    s = ctx.get("stato") if isinstance(ctx, dict) else None
    s = s if isinstance(s, dict) else _locale
    return s.setdefault("D_camp", {"inviate": {}, "contatti": {}, "spenti": [], "spento_tutto": False,
                                   "spontanei": {}, "misurato": None})


def _lim(obs: dict, ctx: dict, chiave: str, default):
    v = come_dict(come_dict(ctx).get("limiti")).get(chiave)
    if v is None:
        v = come_dict(obs.get("limits")).get(chiave)
    return default if v is None else v


def segna_ack(ctx: dict, accettato: bool) -> None:
    """Da chiamare (agente.py) con l'esito dell'ack se la decisione conteneva campagne: un rifiuto le spegne."""
    try:
        if not accettato:
            _stato(ctx)["spento_tutto"] = True
    except Exception:  # noqa: BLE001
        pass


def decidi(obs: dict, ctx: dict, budget: float) -> list[dict]:
    """Lista di campagne {"tipo", "contatti", "puntata_eur"} entro i guardrail (D9)."""
    try:
        return _decidi(come_dict(obs), ctx if isinstance(ctx, dict) else {}, budget)
    except Exception:  # noqa: BLE001
        log.exception("campagne.decidi fallito")
        return []


def _misura(obs: dict, st: dict, tick: int, tipi: set, ctx: dict) -> None:
    """Una volta per turno: ingressi spontanei per tipo e scala delle campagne del turno prima."""
    if st.get("misurato") == tick:
        return
    st["misurato"] = tick
    cer = come_dict(obs.get("cer"))
    lt = come_dict(cer.get("last_tick"))
    tipo_di = {m.get("id"): m.get("type") for m in come_lista(cer.get("members")) if isinstance(m, dict)}
    offerte_prima = set(come_dict(come_dict(come_dict(ctx.get("stato")).get("D_offerte")).get(str(tick - 1))))
    spont: dict = {}
    for e in come_lista(lt.get("entrati")):
        e = come_dict(e)
        if e.get("da") is None and e.get("id") not in offerte_prima and numero(e.get("bonus_eur")) <= 0:
            t = tipo_di.get(e.get("id"))
            if t in tipi:
                spont[t] = spont.get(t, 0) + 1
    prima = st["inviate"].get(str(tick - 1)) or []
    if prima and come_lista(lt.get("errori")):
        st["spento_tutto"] = True   # rifiuto o errore dopo un invio: prudenza, spente per tutta la partita
        return
    fatti = {c["tipo"]: c for c in prima}
    for t in tipi:
        storico = st["spontanei"].setdefault(t, [])
        if t not in fatti:
            storico.append(spont.get(t, 0))
            del storico[:-6]
    for t, c in fatti.items():
        base = sum(st["spontanei"].get(t, [])) / max(len(st["spontanei"].get(t, [])), 1)
        effetto = spont.get(t, 0) - base
        costo = c["contatti"] * c["puntata_eur"]
        v = valore.tipico(t, {"match_start": ctx.get("match_start"), "tick_start": obs.get("tick_start")},
                          obs.get("tick_start"))["incentivo_eur"]
        soglia = SOGLIA_FISSA_EUR + SOGLIA_QUOTA_VALORE * v
        if not come_lista(lt.get("campagne")) and effetto <= 0:
            continue   # nessuna informazione: si resta alla sonda
        cpi = costo / effetto if effetto > 0 else float("inf")
        n = st["contatti"].get(t, c["contatti"])
        if cpi < soglia:
            st["contatti"][t] = n * 2
        elif cpi < 2 * soglia:
            st["contatti"][t] = max(1, n // 2)
        else:
            if t not in st["spenti"]:
                st["spenti"].append(t)


def _decidi(obs: dict, ctx: dict, budget: float) -> list[dict]:
    tick = int(numero(obs.get("tick")))
    tipi_l = [t for t in come_lista(_lim(obs, ctx, "tipi_candidato", [])) if isinstance(t, str)]
    tipi = set(tipi_l)
    st = _stato(ctx)
    if not tipi:
        return []
    _misura(obs, st, tick, tipi, ctx)
    st["inviate"][str(tick)] = []
    for k in [k for k in st["inviate"] if int(k) < tick - 3]:
        del st["inviate"][k]
    cer = come_dict(obs.get("cer"))
    livello = come_dict(ctx.get("semaforo")).get("livello")
    if (tick < 1 or st["spento_tutto"] or numero(cer.get("missed_ticks")) > 0
            or livello in ("giallo", "arancione", "rosso")):
        return []
    max_contatti = int(numero(_lim(obs, ctx, "max_contatti", 0)))
    p_min = numero(_lim(obs, ctx, "puntata_min_eur", 0.0))
    p_max = max(numero(_lim(obs, ctx, "puntata_max_eur", 0.0)), p_min)
    puntata = round(p_min + PUNTATA_FRAZIONE * (p_max - p_min), 2)
    if max_contatti < 1 or puntata <= 0:
        return []
    cfg = ctx.get("cfg")
    quota = getattr(cfg, "CAMPAGNE_QUOTA_SPENDIBILE", 0.10)
    spesa_max = max(0.0, numero(budget)) * quota
    piano_b = [x for x in come_lista(come_dict(ctx.get("segnali")).get("piano_b")) if isinstance(x, str)]
    if "prudenza" in piano_b:
        spesa_max *= PRUDENZA_PIANO_B

    # tipi in ordine di valore: liberi visibili del tipo × valore in avanti tipico
    vctx = {"match_start": ctx.get("match_start"), "tick_start": obs.get("tick_start")}
    liberi: dict = {}
    for c in come_lista(come_dict(obs.get("market")).get("candidates")):
        c = come_dict(c)
        if c.get("type") in tipi and not c.get("cer_attuale"):
            liberi[c["type"]] = liberi.get(c["type"], 0) + 1
    v_tipo = {t: valore.tipico(t, vctx, obs.get("tick_start"))["incentivo_eur"] for t in tipi_l}
    ordine = sorted((t for t in tipi_l if t not in st["spenti"]),
                    key=lambda t: (-(1 + liberi.get(t, 0)) * v_tipo.get(t, 0.0), t))
    attivi = [t for t in ordine if t in st["contatti"]]
    nuovi = [t for t in ordine if t not in st["contatti"]]
    scelta = (attivi + nuovi)[:max(TIPI_SONDA, len(attivi))]

    out, contatti_tot, spesa = [], 0, 0.0
    for t in scelta:
        n = int(st["contatti"].get(t, CONTATTI_SONDA))
        n = min(n, max_contatti - contatti_tot, int((spesa_max - spesa) / puntata) if puntata > 0 else 0)
        if n < CONTATTI_MIN:
            break
        out.append({"tipo": t, "contatti": n, "puntata_eur": puntata})
        st["contatti"].setdefault(t, n)
        contatti_tot += n
        spesa += n * puntata
    st["inviate"][str(tick)] = [dict(c) for c in out]
    return out
