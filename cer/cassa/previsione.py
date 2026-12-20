"""Previsione dei prossimi tre saldi mensili in due scenari (base e prudente), con le stagioni.

Meccaniche usate (misurate sulle registrazioni della manche 1 e della prova interrotta):
- cassa[t+1] = cassa[t] + somma(movimenti[t+1]); i movimenti comprendono già il sociale del turno t.
- Il saldo del mese M arriva nel turno il cui periodo contiene l'ultimo giorno di M: acconto (QUOTA_ACCONTO
  dell'incentivo del mese), premi (listino per kWh del mese), permanenza (€/mese per membro), gestione
  (fissa + per membro), rate dei bonus (un terzo nei saldi del mese d'ingresso e dei due seguenti, solo per chi
  è ancora membro), interessi (INTERESSE_MESE sulla cassa negativa dopo il saldo).
- Quota d'ingresso: entrata a ogni turno per ogni nuovo membro.
Nessun numero di scenario: date dai calendari di match_start o da tick_start/tick_end, limiti da obs/ctx.
Nessuna funzione solleva: con dati mancanti si torna a valori prudenti.
"""
from __future__ import annotations

import logging
import math
from datetime import date, timedelta

from cer import config, mercato
from cer.cassa.comune import (calendario, cassa_eur, entrata_turno, fine_mesi, giorni_mese, listino_obs, n_ticks,
                              pavimento, stato)
from cer.comuni import FASCE, come_dict, come_lista, data, numero
from cer.osservazione import analisi
from cer.sociale.minimo import sociale_minimo

log = logging.getLogger("cassa")


def _membri_attesi(obs, ctx):
    a = analisi.analizza(obs, None, ctx)
    return a, mercato.membri_attesi(a, obs, ctx)


def _tassi(obs, ctx) -> dict:
    """Incentivo e premi al giorno (listino attuale sui kWh dell'ultimo turno). In cache per turno."""
    st = stato(ctx)
    cer = come_dict(obs.get("cer"))
    ytd = come_dict(cer.get("year_to_date"))
    chiave = (obs.get("tick"), len(come_lista(cer.get("members"))), numero(ytd.get("incentivo_maturato")))
    c = st.get("tassi_cache")
    if isinstance(c, dict) and c.get("chiave") == chiave:
        return c["v"]
    inc_g = pre_g = 0.0
    quota_imm = 0.5
    giorni = 1.0
    try:
        a, membri = _membri_attesi(obs, ctx)
        giorni = max(a.giorni, 1.0)
        inc_g = entrata_turno(a) / giorni
        lst = listino_obs(obs)
        tot = mercato.costo_listino(lst, membri)
        pre_g = tot / giorni
        imm = sum(lst[m["categoria"]]["immissione"][f] * m["immissione"][f] for m in membri for f in range(FASCE))
        if tot > 0:
            quota_imm = numero(imm / tot, 0.0, 1.0, 0.5)
    except Exception:  # noqa: BLE001
        log.exception("cassa: tassi non calcolati")
    if inc_g <= 0:  # senza serie: media dell'anno finora
        s = data(obs.get("tick_start"))
        if s:
            trascorsi = (s - date(s.year, 1, 1)).days
            if trascorsi > 0:
                inc_g = numero(ytd.get("incentivo_maturato")) / trascorsi
    v = {"inc_giorno": inc_g, "premi_giorno": max(0.0, pre_g), "quota_imm": quota_imm}
    st["tassi_cache"] = {"chiave": chiave, "v": v}
    return v


def _aggiorna_storia(obs, ctx) -> None:
    """Registro dei bonus (dagli esiti del turno prima) e tassi giornalieri dei turni passati."""
    st = stato(ctx)
    tick = obs.get("tick")
    if not isinstance(tick, int) or st.get("ultimo_tick") == tick:
        return
    st["ultimo_tick"] = tick
    st.setdefault("visto_dal", tick)
    bonus = st.setdefault("bonus", {})
    for e in come_lista(come_dict(come_dict(come_dict(obs.get("cer")).get("last_tick"))).get("entrati")):
        e = come_dict(e)
        if not isinstance(e.get("id"), str):
            continue
        b = numero(e.get("bonus_eur"), 0, 1e5)
        if b > 0:
            bonus[e["id"]] = b
        else:
            bonus.pop(e["id"], None)   # rientro spontaneo: niente rate
    s = data(obs.get("tick_start"))
    if s:
        t = _tassi(obs, ctx)
        # i kWh dell'osservazione sono quelli del turno prima: il tasso vale per i giorni prima di tick_start
        st.setdefault("giorni", {})[str(tick)] = {"fino": s.isoformat(), **t}


def _tasso_giorno(ctx, giorno: date, tick_start: date, attuale: dict, chiave: str) -> float:
    """Tasso del giorno: per i giorni già passati quello registrato del turno che li copriva."""
    if giorno >= tick_start:
        return attuale[chiave]
    migliore = None
    for v in come_dict(stato(ctx).get("giorni")).values():
        f = data(come_dict(v).get("fino"))
        if f and f > giorno and (migliore is None or f < migliore[0]):
            migliore = (f, numero(v.get(chiave)))
    return migliore[1] if migliore else attuale[chiave]


def previsione(obs: dict, ctx: dict, premi_giorno: float | None = None, sociale_turno: float | None = None,
               nuovi_bonus: float = 0.0) -> dict:
    """Prossimi tre saldi mensili in due scenari.
    {"saldi": [{"data": "AAAA-MM-GG", "tick": t, "base": cassa_eur_dopo, "prudente": cassa_eur_dopo,
                "acconto": eur, "premi": eur, "rate": eur, "gestione": eur, "permanenza": eur, "pavimento": eur}],
     "minima_base": eur, "minima_prudente": eur, "acconto_mese": eur atteso del mese corrente, ...}
    premi_giorno: premi al giorno del listino deciso (default: listino attuale, entro il tetto verde).
    sociale_turno: sociale di questo turno (default: puntuale alla quota base).
    nuovi_bonus: bonus delle offerte di questo turno, tutte accettate (in tre rate)."""
    try:
        return _previsione(obs if isinstance(obs, dict) else {}, ctx if isinstance(ctx, dict) else {},
                           premi_giorno, sociale_turno, nuovi_bonus)
    except Exception:  # noqa: BLE001
        log.exception("cassa: previsione fallita")
        return {}


def _stagione(g: date, ampiezza: float) -> float:
    """Sole stagionale relativo (1 ± ampiezza, picco al solstizio d'estate): forma, non livello."""
    doy = g.timetuple().tm_yday
    return max(0.05, 1.0 + ampiezza * math.cos(2 * math.pi * (doy - 172) / 365.0))


def _previsione(obs, ctx, premi_giorno, sociale_turno, nuovi_bonus) -> dict:
    cfg = config.da_contesto(ctx)
    _aggiorna_storia(obs, ctx)
    cer = come_dict(obs.get("cer"))
    ts = data(obs.get("tick_start"))
    cal = calendario(obs, ctx)
    if ts is None or not cal:
        return {}
    t = _tassi(obs, ctx)
    att = dict(t)
    quota_acc = cfg.QUOTA_ACCONTO
    inverno = ts.month < 3 or come_dict(ctx).get("fase") == "presa"
    tetto_q = cfg.PREMI_SU_ACCONTO_INVERNO if inverno else cfg.PREMI_SU_ACCONTO
    if premi_giorno is None:
        # si suppone che il tetto verde dei premi venga applicato da questo turno
        att["premi_giorno"] = min(t["premi_giorno"], tetto_q * quota_acc * t["inc_giorno"])
    else:
        att["premi_giorno"] = max(0.0, numero(premi_giorno))

    membri = [m for m in come_lista(cer.get("members")) if isinstance(m, dict)]
    n_imp = sum(1 for m in membri if m.get("category") == "impresa")
    n_tot = len(membri)
    perm = come_dict(cer.get("permanenza"))
    perm_mese = (numero(perm.get("non_impresa_eur_mese"), 0, 1000) * (n_tot - n_imp)
                 + numero(perm.get("impresa_eur_mese"), 0, 1000) * n_imp)
    gestione = cfg.GESTIONE_FISSA_MESE + cfg.GESTIONE_MEMBRO_MESE * n_tot

    # rate dei bonus già accettati, per mese (chi è ancora membro)
    st = stato(ctx)
    bonus = come_dict(st.get("bonus"))
    rate_mese: dict[tuple[int, int], float] = {}
    for m in membri:
        b = bonus.get(m.get("id"))
        dal = data(m.get("since"))
        if b and dal:
            for k in range(3):
                y, mm = divmod(dal.month - 1 + k, 12)
                chiave = (dal.year + y, mm + 1)
                rate_mese[chiave] = rate_mese.get(chiave, 0.0) + b / 3
    lt = come_dict(cer.get("last_tick"))
    mov = come_dict(lt.get("movimenti_cents"))
    tick = int(numero(obs.get("tick"), 0, 10000))
    if tick - int(numero(st.get("visto_dal"), 0, 10000, tick)) < 6 and tick > 1 and mov.get("rata_bonus") is not None:
        # storia incompleta (riavvio): le rate dell'ultimo saldo calano di un terzo al mese
        r = abs(numero(mov.get("rata_bonus"), -1e9, 1e9)) / 100
        if not bonus:
            for k, f in enumerate((2 / 3, 1 / 3)):
                y, mm = divmod(ts.month - 1 + k, 12)
                rate_mese[(ts.year + y, mm + 1)] = rate_mese.get((ts.year + y, mm + 1), 0.0) + r * f
    spontanei = sum(1 for e in come_lista(lt.get("entrati")) if numero(come_dict(e).get("bonus_eur")) <= 0)

    ytd = come_dict(cer.get("year_to_date"))
    if sociale_turno is None:
        sociale_turno = max(sociale_minimo(obs),
                            cfg.QUOTA_SOCIALE_BASE * numero(ytd.get("incentivo_maturato")) - numero(ytd.get("sociale")))
    cassa0 = cassa_eur(obs)
    base = prud = cassa0
    saldi = []
    # scenario prudente (maltempo): acconto × ACCONTO_PRUDENTE; calano anche i premi sull'immissione e il
    # sociale futuro (legato all'incentivo), non i premi sul prelievo
    calo = 1.0 - cfg.ACCONTO_PRUDENTE
    f_premi_prud = 1.0 - calo * numero(t.get("quota_imm"), 0.0, 1.0, 0.5)
    # stagioni: i tassi misurati valgono per il turno appena chiuso; nei giorni futuri incentivo e premi
    # sull'immissione seguono il sole stagionale (la prova di cer_05 è finita insolvente perché la previsione
    # non vedeva il crollo dell'acconto di novembre e dicembre)
    q_imm = numero(t.get("quota_imm"), 0.0, 1.0, 0.5)
    durata = numero(come_dict(come_dict(ctx).get("match_start")).get("tick_days"), 1, 60, 15)
    s_rif = _stagione(ts - timedelta(days=int(durata / 2)), cfg.STAGIONE_AMPIEZZA)
    for (k, s, e) in cal:
        giorni = (e - s).days + 1
        soc = numero(sociale_turno) if k == tick else cfg.QUOTA_SOCIALE_BASE * att["inc_giorno"] * giorni
        quote = cfg.QUOTA_INGRESSO_EUR * spontanei
        base += quote - soc
        # sotto stress il sociale futuro scende al minimo legale (è quello che fa il semaforo arancione)
        soc_min = 1.05 * 0.05 * att["inc_giorno"] * giorni * cfg.ACCONTO_PRUDENTE
        prud -= soc if k == tick else min(soc, soc_min)
        for fm in fine_mesi(s, e):
            inizio = fm.replace(day=1)
            inc = pre = 0.0
            g = inizio
            while g <= fm:
                fs = 1.0
                if g >= ts:
                    fs = min(3.0, max(0.25, _stagione(g, cfg.STAGIONE_AMPIEZZA) / s_rif))
                inc += _tasso_giorno(ctx, g, ts, att, "inc_giorno") * fs
                pre += _tasso_giorno(ctx, g, ts, att, "premi_giorno") * (1.0 - q_imm + q_imm * fs)
                g += timedelta(days=1)
            acconto = quota_acc * inc
            rate = rate_mese.get((fm.year, fm.month), 0.0)
            n_saldo = len(saldi) + 1
            rate_nuove = numero(nuovi_bonus) * min(n_saldo, 3) / 3 - (numero(nuovi_bonus) * min(n_saldo - 1, 3) / 3)
            uscite = rate + rate_nuove + gestione + perm_mese
            base += acconto - pre - uscite
            prud += cfg.ACCONTO_PRUDENTE * acconto - pre * f_premi_prud - uscite
            ib = cfg.INTERESSE_MESE * max(0.0, -base)
            ip = cfg.INTERESSE_MESE * max(0.0, -prud)
            base -= ib
            prud -= ip
            saldi.append({"data": fm.isoformat(), "tick": k, "base": round(base, 2), "prudente": round(prud, 2),
                          "acconto": round(acconto, 2), "premi": round(pre, 2), "rate": round(rate + rate_nuove, 2),
                          "gestione": round(gestione, 2), "permanenza": round(perm_mese, 2),
                          "interessi": round(ip, 2), "pavimento": pavimento(ctx, fm)})
        if len(saldi) >= 3:
            break
    saldi = saldi[:3]
    acconto_mese = quota_acc * att["inc_giorno"] * giorni_mese(ts)
    if saldi and saldi[0]["data"][:7] == ts.isoformat()[:7]:
        acconto_mese = saldi[0]["acconto"]
    return {
        "saldi": saldi,
        "minima_base": round(min([cassa0] + [x["base"] for x in saldi]), 2),
        "minima_prudente": round(min([cassa0] + [x["prudente"] for x in saldi]), 2),
        "acconto_mese": round(acconto_mese, 2),
        "inc_giorno": round(att["inc_giorno"], 2),
        "premi_giorno": round(att["premi_giorno"], 2),
        "sociale_turno": round(numero(sociale_turno), 2),
        "cassa": round(cassa0, 2),
        # cassa dopo l'ultimo saldo della partita, se è nell'orizzonte (dicembre all'ultimo turno)
        "dopo_ultimo_saldo_base": (saldi[-1]["base"] if saldi and cal and saldi[-1]["tick"] == cal[-1][0]
                                   and n_ticks(obs, ctx) and cal[-1][0] >= n_ticks(obs, ctx) - 1 else None),
    }
