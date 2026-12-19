"""Pacchetto B: previsione dei prossimi saldi, semaforo di cassa, spendibile, budget a impegni, sociale, tetto premi.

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

import calendar
import logging
import math
from datetime import date, timedelta

from cer import config
from cer.sicurezza import CATEGORIE, FASCE, _d, _l, numero, sociale_minimo

log = logging.getLogger("cassa")
LIVELLI = ("verde", "giallo", "arancione", "rosso")


# ------------------------------------------------------------------ utilità

def _cfg(ctx) -> config.Config:
    c = _d(ctx).get("cfg")
    return c if isinstance(c, config.Config) else config.Config()


def _data(x) -> date | None:
    try:
        return date.fromisoformat(str(x)[:10])
    except (TypeError, ValueError):
        return None


def _stato(ctx) -> dict:
    if not isinstance(ctx, dict):
        return {}
    st = ctx.get("stato")
    if not isinstance(st, dict):
        st = ctx["stato"] = {}
    c = st.get("cassa")
    if not isinstance(c, dict):
        c = st["cassa"] = {"bonus": {}, "ytd": {}, "tassi": {}, "sem": {}}
    return c


def _fine_mese(d: date) -> date:
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def _giorni_mese(d: date) -> int:
    return calendar.monthrange(d.year, d.month)[1]


def _cassa(obs) -> float:
    return numero(_d(_d(obs).get("cer")).get("cash_cents"), -1e12, 1e12) / 100


def _fido(obs, ctx) -> float:
    lim = _d(_d(ctx).get("limiti"))
    v = _d(_d(obs).get("limits")).get("fido_eur", lim.get("fido_eur"))
    if v is None:
        v = _d(_d(_d(ctx).get("match_start")).get("limits")).get("fido_eur")
    return numero(v, 0.0, 1e7, 7500.0) if v is not None else 7500.0


def _n_ticks(obs, ctx) -> int:
    n = numero(_d(obs).get("n_ticks"), 1, 10000, 0)
    if not n:
        n = numero(_d(_d(ctx).get("match_start")).get("n_ticks"), 1, 10000, 0)
    return int(n) if n else 0


def ultimo_turno(obs, ctx) -> bool:
    n = _n_ticks(obs, ctx)
    return bool(n) and int(numero(_d(obs).get("tick"), 0, 10000)) >= n - 1


def _calendario(obs, ctx) -> list[tuple[int, date, date]]:
    """Turni dal corrente all'ultimo: (tick, inizio, fine). Da match_start se c'è, altrimenti sintetici."""
    tick = int(numero(_d(obs).get("tick"), 0, 10000))
    n = _n_ticks(obs, ctx)
    out = []
    for c in _l(_d(_d(ctx).get("match_start")).get("calendar")):
        c = _d(c)
        t, s, e = c.get("tick"), _data(c.get("from")), _data(c.get("to"))
        if isinstance(t, int) and not isinstance(t, bool) and s and e and e >= s and t >= tick:
            out.append((t, s, e))
    out.sort()
    s, e = _data(_d(obs).get("tick_start")), _data(_d(obs).get("tick_end"))
    if s and e and e >= s and (not out or out[0][0] != tick or out[0][1] != s):
        out = [(tick, s, e)]   # calendario assente o non coerente: si sintetizza dal turno corrente
        durata = (e - s).days + 1
        fine_anno = date(s.year, 12, 31)
        t, cur = tick, e
        while (not n or t < n - 1) and cur < fine_anno and len(out) < 60:
            t += 1
            s2 = cur + timedelta(days=1)
            cur = min(s2 + timedelta(days=durata - 1), fine_anno)
            out.append((t, s2, cur))
    return out


def _fine_mesi(s: date, e: date) -> list[date]:
    out, d = [], _fine_mese(s)
    while d <= e:
        out.append(d)
        d = _fine_mese(d + timedelta(days=1))
    return out


def pavimento(ctx, giorno: date | None) -> float:
    """−PONTE_FIDO_INIZIO_EUR fino a PONTE_FINO_AL (mese-giorno, nell'anno della partita), poi zero."""
    cfg = _cfg(ctx)
    if giorno is None:
        return 0.0
    try:
        m, g = (int(x) for x in str(cfg.PONTE_FINO_AL).split("-")[:2])
        limite = date(giorno.year, m, min(g, calendar.monthrange(giorno.year, m)[1]))
    except (TypeError, ValueError):
        return 0.0
    return -abs(cfg.PONTE_FIDO_INIZIO_EUR) if giorno <= limite else 0.0


# ------------------------------------------------------------------ tassi e storia

def _membri_attesi(obs, ctx):
    from cer.osservazione import analisi
    from cer import strategia
    a = analisi.analizza(obs, None, ctx)
    return a, strategia._membri_attesi(a, obs, ctx)


def entrata_turno(a) -> float:
    """Incentivo atteso nel turno (stessa formula di strategia.applica_tetti)."""
    try:
        return max(0.0, a.tariffa * sum(a.cond_f) * (a.giorni * 24 / max(a.ore_osservate, 1)))
    except Exception:  # noqa: BLE001
        return 0.0


def _listino_obs(obs) -> dict:
    lst = _d(_d(obs.get("cer")).get("listino"))
    return {c: {k: [numero(v, 0, 10) for v in (_l(_d(lst.get(c)).get(k)) + [0.0] * FASCE)[:FASCE]]
                for k in ("immissione", "prelievo")} for c in CATEGORIE}


def _tassi(obs, ctx) -> dict:
    """Incentivo e premi al giorno (listino attuale sui kWh dell'ultimo turno). In cache per turno."""
    st = _stato(ctx)
    cer = _d(obs.get("cer"))
    ytd = _d(cer.get("year_to_date"))
    chiave = (obs.get("tick"), len(_l(cer.get("members"))), numero(ytd.get("incentivo_maturato")))
    c = st.get("tassi_cache")
    if isinstance(c, dict) and c.get("chiave") == chiave:
        return c["v"]
    inc_g = pre_g = 0.0
    quota_imm = 0.5
    giorni = 1.0
    try:
        from cer import strategia
        a, membri = _membri_attesi(obs, ctx)
        giorni = max(a.giorni, 1.0)
        inc_g = entrata_turno(a) / giorni
        lst = _listino_obs(obs)
        tot = strategia.costo_listino(lst, membri)
        pre_g = tot / giorni
        imm = sum(lst[m["cat"]]["immissione"][f] * m["imm"][f] for m in membri for f in range(FASCE))
        if tot > 0:
            quota_imm = numero(imm / tot, 0.0, 1.0, 0.5)
    except Exception:  # noqa: BLE001
        log.exception("cassa: tassi non calcolati")
    if inc_g <= 0:  # senza serie: media dell'anno finora
        s = _data(obs.get("tick_start"))
        if s:
            trascorsi = (s - date(s.year, 1, 1)).days
            if trascorsi > 0:
                inc_g = numero(ytd.get("incentivo_maturato")) / trascorsi
    v = {"inc_giorno": inc_g, "premi_giorno": max(0.0, pre_g), "quota_imm": quota_imm}
    st["tassi_cache"] = {"chiave": chiave, "v": v}
    return v


def _aggiorna_storia(obs, ctx) -> None:
    """Registro dei bonus (dagli esiti del turno prima) e tassi giornalieri dei turni passati."""
    st = _stato(ctx)
    tick = obs.get("tick")
    if not isinstance(tick, int) or st.get("ultimo_tick") == tick:
        return
    st["ultimo_tick"] = tick
    st.setdefault("visto_dal", tick)
    bonus = st.setdefault("bonus", {})
    for e in _l(_d(_d(_d(obs.get("cer")).get("last_tick"))).get("entrati")):
        e = _d(e)
        if not isinstance(e.get("id"), str):
            continue
        b = numero(e.get("bonus_eur"), 0, 1e5)
        if b > 0:
            bonus[e["id"]] = b
        else:
            bonus.pop(e["id"], None)   # rientro spontaneo: niente rate
    s = _data(obs.get("tick_start"))
    if s:
        t = _tassi(obs, ctx)
        # i kWh dell'osservazione sono quelli del turno prima: il tasso vale per i giorni prima di tick_start
        st.setdefault("giorni", {})[str(tick)] = {"fino": s.isoformat(), **t}


def _tasso_giorno(ctx, giorno: date, tick_start: date, attuale: dict, chiave: str) -> float:
    """Tasso del giorno: per i giorni già passati quello registrato del turno che li copriva."""
    if giorno >= tick_start:
        return attuale[chiave]
    migliore = None
    for v in _d(_stato(ctx).get("giorni")).values():
        f = _data(_d(v).get("fino"))
        if f and f > giorno and (migliore is None or f < migliore[0]):
            migliore = (f, numero(v.get(chiave)))
    return migliore[1] if migliore else attuale[chiave]


# ------------------------------------------------------------------ previsione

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
    cfg = _cfg(ctx)
    _aggiorna_storia(obs, ctx)
    cer = _d(obs.get("cer"))
    ts = _data(obs.get("tick_start"))
    cal = _calendario(obs, ctx)
    if ts is None or not cal:
        return {}
    t = _tassi(obs, ctx)
    att = dict(t)
    quota_acc = cfg.QUOTA_ACCONTO
    inverno = ts.month < 3 or _d(ctx).get("fase") == "presa"
    tetto_q = cfg.PREMI_SU_ACCONTO_INVERNO if inverno else cfg.PREMI_SU_ACCONTO
    if premi_giorno is None:
        # si suppone che il tetto verde dei premi venga applicato da questo turno
        att["premi_giorno"] = min(t["premi_giorno"], tetto_q * quota_acc * t["inc_giorno"])
    else:
        att["premi_giorno"] = max(0.0, numero(premi_giorno))

    membri = [m for m in _l(cer.get("members")) if isinstance(m, dict)]
    n_imp = sum(1 for m in membri if m.get("category") == "impresa")
    n_tot = len(membri)
    perm = _d(cer.get("permanenza"))
    perm_mese = (numero(perm.get("non_impresa_eur_mese"), 0, 1000) * (n_tot - n_imp)
                 + numero(perm.get("impresa_eur_mese"), 0, 1000) * n_imp)
    gestione = cfg.GESTIONE_FISSA_MESE + cfg.GESTIONE_MEMBRO_MESE * n_tot

    # rate dei bonus già accettati, per mese (chi è ancora membro)
    st = _stato(ctx)
    bonus = _d(st.get("bonus"))
    rate_mese: dict[tuple[int, int], float] = {}
    for m in membri:
        b = bonus.get(m.get("id"))
        dal = _data(m.get("since"))
        if b and dal:
            for k in range(3):
                y, mm = divmod(dal.month - 1 + k, 12)
                chiave = (dal.year + y, mm + 1)
                rate_mese[chiave] = rate_mese.get(chiave, 0.0) + b / 3
    lt = _d(cer.get("last_tick"))
    mov = _d(lt.get("movimenti_cents"))
    tick = int(numero(obs.get("tick"), 0, 10000))
    if tick - int(numero(st.get("visto_dal"), 0, 10000, tick)) < 6 and tick > 1 and mov.get("rata_bonus") is not None:
        # storia incompleta (riavvio): le rate dell'ultimo saldo calano di un terzo al mese
        r = abs(numero(mov.get("rata_bonus"), -1e9, 1e9)) / 100
        if not bonus:
            for k, f in enumerate((2 / 3, 1 / 3)):
                y, mm = divmod(ts.month - 1 + k, 12)
                rate_mese[(ts.year + y, mm + 1)] = rate_mese.get((ts.year + y, mm + 1), 0.0) + r * f
    spontanei = sum(1 for e in _l(lt.get("entrati")) if numero(_d(e).get("bonus_eur")) <= 0)

    ytd = _d(cer.get("year_to_date"))
    if sociale_turno is None:
        sociale_turno = max(sociale_minimo(obs),
                            cfg.QUOTA_SOCIALE_BASE * numero(ytd.get("incentivo_maturato")) - numero(ytd.get("sociale")))
    cassa0 = _cassa(obs)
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
    durata = numero(_d(_d(ctx).get("match_start")).get("tick_days"), 1, 60, 15)
    s_rif = _stagione(ts - timedelta(days=int(durata / 2)), cfg.STAGIONE_AMPIEZZA)
    for (k, s, e) in cal:
        giorni = (e - s).days + 1
        soc = numero(sociale_turno) if k == tick else cfg.QUOTA_SOCIALE_BASE * att["inc_giorno"] * giorni
        quote = cfg.QUOTA_INGRESSO_EUR * spontanei
        base += quote - soc
        # sotto stress il sociale futuro scende al minimo legale (è quello che fa il semaforo arancione)
        soc_min = 1.05 * 0.05 * att["inc_giorno"] * giorni * cfg.ACCONTO_PRUDENTE
        prud -= soc if k == tick else min(soc, soc_min)
        for fm in _fine_mesi(s, e):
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
    acconto_mese = quota_acc * att["inc_giorno"] * _giorni_mese(ts)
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
                                   and _n_ticks(obs, ctx) and cal[-1][0] >= _n_ticks(obs, ctx) - 1 else None),
    }


# ------------------------------------------------------------------ semaforo

def _riserva(prev: dict, obs, ctx) -> float:
    cfg = _cfg(ctx)
    r = max(cfg.RISERVA_MIN_EUR, cfg.RISERVA_METEO * numero(_d(prev).get("acconto_mese")))
    if ultimo_turno(obs, ctx):
        r = min(r, cfg.SOCIALE_ULTIMO_MARGINE_EUR)
    return r


def _margini(prev: dict, n: int = 2) -> list[float]:
    return [x["prudente"] - x["pavimento"] for x in _l(_d(prev).get("saldi"))[:n]]


def semaforo(obs: dict, ctx: dict) -> dict:
    """{"livello": "verde"|"giallo"|"arancione"|"rosso", "pavimento": eur, "riserva": eur,
        "tetto_premi": eur premi del mese ammessi o None, "budget_impegni": eur per bonus/campagne,
        "sociale_ammesso": "pieno"|"base"|"minimo", "spendibile": eur}"""
    try:
        return _semaforo(obs if isinstance(obs, dict) else {}, ctx if isinstance(ctx, dict) else {})
    except Exception:  # noqa: BLE001
        log.exception("cassa: semaforo fallito")
        return {"livello": "giallo", "pavimento": 0.0, "riserva": _cfg(ctx).RISERVA_MIN_EUR, "tetto_premi": None,
                "budget_impegni": 0.0, "sociale_ammesso": "minimo", "spendibile": 0.0}


def _semaforo(obs, ctx) -> dict:
    cfg = _cfg(ctx)
    prev = ctx.get("previsione") if isinstance(ctx.get("previsione"), dict) and ctx.get("previsione") else None
    if prev is None:
        prev = previsione(obs, ctx)
    cassa0 = _cassa(obs)
    fido = _fido(obs, ctx)
    riserva = _riserva(prev, obs, ctx)
    marg = _margini(prev) or [cassa0 - pavimento(ctx, _data(obs.get("tick_start")))]
    m = min(marg)
    if m >= riserva:
        grezzo = 0
    elif m >= 0:
        grezzo = 1
    else:
        grezzo = 2
    minima = min([cassa0] + [x["prudente"] for x in _l(prev.get("saldi"))[:2]])
    if cassa0 < -cfg.CRISI_ROSSO_FIDO * fido or minima < -0.8 * fido:
        grezzo = 3

    # isteresi: si peggiora subito, si migliora solo dopo due turni buoni di fila
    st = _stato(ctx)
    tick = obs.get("tick")
    sem = st.get("sem") if isinstance(st.get("sem"), dict) else {}
    if sem.get("tick") == tick:      # ricalcolo nello stesso turno: si riparte dallo stato del turno prima
        sem = _d(sem.get("prima"))
    livello_prec = int(numero(sem.get("livello"), 0, 3))
    buoni = int(numero(sem.get("buoni"), 0, 100))
    arancioni = int(numero(sem.get("arancioni"), 0, 100))
    m_prec = sem.get("margine")
    if grezzo == 2:
        migliora = isinstance(m_prec, (int, float)) and m > m_prec + 1.0
        arancioni = 0 if migliora else arancioni + 1
        if arancioni >= 3:
            grezzo = 3
    else:
        arancioni = 0
    if not sem:
        livello = grezzo
    elif grezzo >= livello_prec:
        livello, buoni = grezzo, 0
    else:
        buoni += 1
        livello = grezzo if buoni >= 2 else livello_prec
        if buoni >= 2:
            buoni = 0
    nuovo = {"tick": tick, "livello": livello, "buoni": buoni, "arancioni": arancioni, "margine": m}
    nuovo["prima"] = {k: v for k, v in sem.items() if k != "prima"}
    st["sem"] = nuovo

    nome = LIVELLI[livello]
    pav = pavimento(ctx, _data(obs.get("tick_start")))
    acc = numero(prev.get("acconto_mese"))
    tetto = None
    if nome == "rosso":
        tetto = cfg.CRISI_PREMI_ROSSO * acc
    elif acc > 0:
        ts = _data(obs.get("tick_start"))
        inverno = bool(ts and ts.month < 3) or ctx.get("fase") == "presa"
        tetto = (cfg.PREMI_SU_ACCONTO_INVERNO if inverno else cfg.PREMI_SU_ACCONTO) * acc
    sociale = "minimo" if nome in ("arancione", "rosso") or cassa0 < 0 else ("pieno" if nome == "verde" else "base")
    out = {"livello": nome, "pavimento": pav, "riserva": round(riserva, 2), "tetto_premi": tetto,
           "sociale_ammesso": sociale, "margine": round(m, 2), "minima_prudente": round(minima, 2),
           "acconto_mese": round(acc, 2), "margini": [round(x, 2) for x in marg]}
    out["spendibile"] = round(_spendibile(obs, ctx, out, prev, rosso=True), 2)
    out["budget_impegni"] = round(_budget_da_previsione(obs, ctx, out, prev), 2)
    return out


# ------------------------------------------------------------------ spendibile e budget

def _rosso_ammesso(ctx, prev) -> bool:
    """Il rosso a inizio anno solo se, nello scenario prudente, la cassa torna sopra zero all'ultimo saldo entro
    PONTE_FINO_AL. Si controlla solo quando quel saldo è fra i due prossimi (prima non lo si vede bene)."""
    saldi = _l(_d(prev).get("saldi"))[:3]
    for i, s in enumerate(saldi):
        if s["pavimento"] < 0 and i + 1 < len(saldi) and saldi[i + 1]["pavimento"] >= 0 and i <= 1:
            return s["prudente"] >= 0
    return True


def _spendibile(obs, ctx, sem, prev, rosso: bool = True) -> float:
    """Spesa discrezionale del turno (oltre il minimo legale del sociale).
    Si prende il minimo fra (a) cassa netta − pavimento − riserva minima e (b) il margine sul pavimento della
    cassa prevista nello scenario prudente ai due prossimi saldi, con il solo sociale minimo in questo turno.
    La riserva meteo (RISERVA_METEO × acconto) è già dentro lo scenario prudente (acconto ridotto): contarla
    anche qui toglierebbe tutta la cassa d'estate (misurato sulla manche 1: sociale fermo per mesi).
    Ultimo turno: cassa − SOCIALE_ULTIMO_MARGINE_EUR, e la cassa prevista dopo l'ultimo saldo resta sopra zero."""
    cfg = _cfg(ctx)
    cassa0 = _cassa(obs)
    ammesso = rosso and _rosso_ammesso(ctx, prev)
    pav = numero(_d(sem).get("pavimento"), -1e7, 0.0) if ammesso else 0.0
    minimo = sociale_minimo(obs)
    p2 = previsione(obs, ctx, sociale_turno=minimo)
    if ultimo_turno(obs, ctx):
        dopo = p2.get("dopo_ultimo_saldo_base")
        lim = cassa0 - minimo - cfg.SOCIALE_ULTIMO_MARGINE_EUR
        return min(lim, numero(dopo, -1e9, 1e9)) if dopo is not None else lim
    a = cassa0 - minimo - pav - cfg.RISERVA_MIN_EUR
    marg = [x["prudente"] - (x["pavimento"] if ammesso else max(0.0, x["pavimento"]))
            for x in _l(p2.get("saldi"))[:2]]
    return min([a] + marg)


def spendibile(obs: dict, ctx: dict, rosso: bool = True) -> float:
    """Cassa netta − pavimento − riserva (B1), senza il doppio conteggio del debito (la cassa è già netta).
    rosso=False: pavimento zero (per sociale in più e campagne, che non usano mai il rosso)."""
    try:
        obs = obs if isinstance(obs, dict) else {}
        ctx = ctx if isinstance(ctx, dict) else {}
        sem = ctx.get("semaforo") if isinstance(ctx.get("semaforo"), dict) and ctx.get("semaforo") else None
        prev = ctx.get("previsione") if isinstance(ctx.get("previsione"), dict) and ctx.get("previsione") else None
        if prev is None:
            prev = previsione(obs, ctx)
        if sem is None:
            sem = {"pavimento": pavimento(ctx, _data(obs.get("tick_start"))), "riserva": _riserva(prev, obs, ctx)}
        return _spendibile(obs, ctx, sem, prev, rosso)
    except Exception:  # noqa: BLE001
        log.exception("cassa: spendibile fallito")
        return min(0.0, _cassa(obs if isinstance(obs, dict) else {}))


def _budget_da_previsione(obs, ctx, sem, prev) -> float:
    """Budget di bonus (in tre rate) che tiene la cassa prevista prudente sopra il pavimento a ogni saldo."""
    cfg = _cfg(ctx)
    livello = _d(sem).get("livello")
    max_n = int(numero(_d(_d(obs).get("limits")).get("max_offerte", _d(ctx.get("limiti")).get("max_offerte")), 0, 1000))
    if livello in ("arancione", "rosso"):
        # solo offerte che si pagano da sole (bonus entro la quota d'ingresso): peso nello zaino bonus + quota
        return 2 * cfg.QUOTA_INGRESSO_EUR * min(max_n, 10)
    saldi = _l(_d(prev).get("saldi"))
    if not saldi:
        return 0.0
    rosso_ok = _rosso_ammesso(ctx, prev)
    riserva = numero(sem.get("riserva")) if livello == "giallo" else 0.0
    vincoli = []
    for i, s in enumerate(saldi):
        k = i + 1
        pav = s["pavimento"] if rosso_ok else 0.0
        quota = 1.0 if livello == "giallo" and k >= 2 else min(k, 3) / 3  # giallo: rientro entro due saldi
        vincoli.append((s["prudente"] - pav - riserva) / quota)
    b = max(0.0, min(vincoli))
    bonus_max = numero(_d(_d(obs).get("limits")).get("bonus_max_eur"), 0, 1e5)
    return min(b, (bonus_max + cfg.QUOTA_INGRESSO_EUR) * max_n)


def budget_offerte(obs: dict, a, par: dict, membri, listino, soc: float, perm_costo: float, ctx: dict) -> float:
    """Budget a impegni per offerte e campagne (B7): previsione rifatta con il listino deciso e il sociale del
    turno; le rate delle nuove offerte (tutte accettate) non portano la cassa prudente sotto il pavimento.
    I premi si pagano col saldo: non si tolgono dalla cassa di oggi."""
    try:
        from cer import strategia
        giorni = max(numero(getattr(a, "giorni", 1.0), 1.0, 400.0, 1.0), 1.0)
        pre_g = strategia.costo_listino(listino, membri) / giorni
        prev = previsione(obs, ctx, premi_giorno=pre_g, sociale_turno=soc)
        sem = ctx.get("semaforo") if isinstance(ctx, dict) and isinstance(ctx.get("semaforo"), dict) else None
        if not sem:
            sem = semaforo(obs, ctx)
        b = _budget_da_previsione(obs, ctx, sem, prev)
        if isinstance(ctx, dict):
            ctx["budget_impegni"] = {"budget": round(b, 2), "minima_prudente": prev.get("minima_prudente"),
                                     "livello": sem.get("livello")}
        return round(max(0.0, b), 2)
    except Exception:  # noqa: BLE001
        log.exception("cassa: budget_offerte fallito")
        return 0.0


# ------------------------------------------------------------------ sociale

def sociale(obs: dict, a, par: dict, ctx: dict) -> float:
    """Sociale puntuale (QUOTA_SOCIALE_BASE × incentivo maturato − già versato, per intero, entro lo spendibile
    senza rosso) e, all'ultimo turno, la cassa oltre SOCIALE_ULTIMO_MARGINE_EUR purché la cassa prevista dopo il
    saldo di dicembre resti sopra zero. Semaforo arancione/rosso o cassa sotto zero: solo il minimo legale."""
    try:
        obs = obs if isinstance(obs, dict) else {}
        ctx = ctx if isinstance(ctx, dict) else {}
        cfg = _cfg(ctx)
        minimo = sociale_minimo(obs)
        ytd = _d(_d(obs.get("cer")).get("year_to_date"))
        puntuale = max(0.0, cfg.QUOTA_SOCIALE_BASE * numero(ytd.get("incentivo_maturato")) - numero(ytd.get("sociale")))
        sem = ctx.get("semaforo") if isinstance(ctx.get("semaforo"), dict) and ctx.get("semaforo") else semaforo(obs, ctx)
        cassa0 = _cassa(obs)
        if sem.get("sociale_ammesso") == "minimo" or cassa0 < 0:
            return round(minimo, 2)
        # spendibile senza rosso = quanto si può versare oltre il minimo legale
        oltre = max(0.0, spendibile(obs, ctx, rosso=False))
        soc = min(puntuale, minimo + oltre)
        if ultimo_turno(obs, ctx):
            # ultimo turno: tutta la cassa oltre il margine, purché dopo il saldo di dicembre resti sopra zero
            soc = max(soc, minimo + oltre)
        return round(max(minimo, soc), 2)
    except Exception:  # noqa: BLE001
        log.exception("cassa: sociale fallito")
        return round(sociale_minimo(obs if isinstance(obs, dict) else {}), 2)


# ------------------------------------------------------------------ tetto premi

def _riduci(listino, membri, cats, riduzione, minimo_voce) -> float:
    """Riduce il costo del listino di `riduzione` (per turno) scalando le voci delle categorie in ordine,
    mai sotto minimo_voce(cat, chiave, f, valore). Ritorna la riduzione ottenuta."""
    from cer import strategia
    fatta = 0.0
    for cat in cats:
        resto = riduzione - fatta
        if resto <= 1e-6:
            break
        orig = {k: list(listino[cat][k]) for k in ("immissione", "prelievo")}
        c0 = strategia.costo_listino(listino, membri, cat)

        def applica(fatt):
            for k in ("immissione", "prelievo"):
                listino[cat][k] = [round(max(v * fatt, minimo_voce(cat, k, f, v)), 4) for f, v in enumerate(orig[k])]
            return c0 - strategia.costo_listino(listino, membri, cat)

        if applica(0.0) <= resto + 1e-6:
            fatta += c0 - strategia.costo_listino(listino, membri, cat)
            continue
        lo, hi = 0.0, 1.0
        for _ in range(30):
            mid = (lo + hi) / 2
            if applica(mid) > resto:
                lo = mid
            else:
                hi = mid
        fatta += applica(hi)
    return fatta


def tetto_premi(listino: dict, a, obs: dict, membri, par: dict, ctx: dict, info: dict) -> None:
    """Tetto ai premi attesi sull'acconto atteso (B4) e tagli del semaforo. Usato se USA_CRISI.
    Verde/giallo: premi del mese entro PREMI_SU_ACCONTO (o _INVERNO) dell'acconto, tagli max CALO_MAX_VOCE.
    Arancione: tetto per tornare sopra il pavimento entro due saldi, tagli max CALO_MAX_VOCE, prima non_impresa.
    Rosso: un solo taglio a CRISI_PREMI_ROSSO dell'acconto, imprese per ultime; poi listino fermo 3 turni."""
    try:
        _tetto_premi(listino, a, obs, membri, par, ctx, info)
    except Exception as e:  # noqa: BLE001
        log.exception("cassa: tetto_premi fallito")
        if isinstance(info, dict):
            info["cassa_tetto"] = {"errore": repr(e)[:120]}


def _tetto_premi(listino, a, obs, membri, par, ctx, info) -> None:
    from cer import strategia
    cfg = _cfg(ctx)
    st = _stato(ctx)
    tick = int(numero(obs.get("tick"), 0, 10000))
    prima = _listino_obs(obs)
    out = {}
    info["cassa_tetto"] = out
    fermo = int(numero(st.get("fermo_fino"), -1, 10000, -1)) >= tick and any(
        any(prima[c][k]) for c in CATEGORIE for k in ("immissione", "prelievo"))
    if fermo:
        # dopo il taglio rosso nessun aumento, ma i cali di stagione restano possibili: con il listino bloccato
        # del tutto, in autunno i premi superavano l'acconto (ciclo chiuso, estate −35%: premi di dicembre 21.800 €
        # contro 7.400 € di acconto, cassa a fine anno −24.700 €)
        for c in CATEGORIE:
            for k in ("immissione", "prelievo"):
                listino[c][k] = [round(min(v, o), 4) for v, o in zip(listino[c][k], prima[c][k])]
        out["fermo"] = True
    giorni = max(numero(getattr(a, "giorni", 1.0), 1.0, 400.0, 1.0), 1.0)
    ts = _data(obs.get("tick_start"))
    gm = _giorni_mese(ts) if ts else 30
    acconto = cfg.QUOTA_ACCONTO * entrata_turno(a) / giorni * gm
    costo = strategia.costo_listino(listino, membri)
    costo_mese = costo / giorni * gm
    sem = ctx.get("semaforo") if isinstance(ctx.get("semaforo"), dict) and ctx.get("semaforo") else semaforo(obs, ctx)
    livello = sem.get("livello", "verde")
    out.update({"livello": livello, "acconto_mese": round(acconto, 2), "premi_mese_prima": round(costo_mese, 2)})
    if acconto <= 0 or costo <= 0:
        out["azione"] = "nessun dato"
        return
    inverno = bool(ts and ts.month < 3) or ctx.get("fase") == "presa"
    tetto = (cfg.PREMI_SU_ACCONTO_INVERNO if inverno else cfg.PREMI_SU_ACCONTO) * acconto
    passo = lambda c, k, f, v: min(v, (1 - cfg.CALO_MAX_VOCE) * prima[c][k][f])  # noqa: E731
    ordine = list(CATEGORIE)  # verde/giallo: tutte insieme (prima non_impresa poi impresa a pari passo)
    rosso_prima = st.get("rosso_ultimo_tick") == tick - 1
    if livello == "rosso":
        st["rosso_ultimo_tick"] = tick
        tetto = min(tetto, cfg.CRISI_PREMI_ROSSO * acconto)
        if not st.get("rosso_tagliato") or not rosso_prima:
            # un solo taglio deciso per episodio di rosso; nei turni dopo, se serve ancora, tagli a passi
            passo = lambda c, k, f, v: 0.0  # noqa: E731
            out["azione"] = "taglio rosso"
        else:
            out["azione"] = "rosso, tagli a passi"
    elif livello == "arancione":
        passo = lambda c, k, f, v: min(v, (1 - cfg.CALO_MAX_ARANCIONE) * prima[c][k][f])  # noqa: E731
        deficit = [max(0.0, -m) / (i + 1) for i, m in enumerate(_l(sem.get("margini")))]
        if deficit:
            tetto = min(tetto, max(0.0, costo_mese - max(deficit)))
        out["azione"] = "tetto arancione"
    else:
        out["azione"] = "tetto verde"
    if livello != "rosso":
        st["rosso_tagliato"] = False
    out["tetto_mese"] = round(tetto, 2)
    if costo_mese <= tetto:
        return
    if out.get("azione") == "taglio rosso":  # il listino resta fermo (solo cali) solo dopo un taglio vero
        st["fermo_fino"] = tick + 3
        st["rosso_tagliato"] = True
    riduzione = (costo_mese - tetto) / gm * giorni
    if livello in ("rosso", "arancione"):
        _riduci(listino, membri, ordine, riduzione, passo)
    else:
        # proporzionale sulle due categorie, con il limite di calo per voce
        f_lo, f_hi = 0.0, 1.0
        orig = {c: {k: list(listino[c][k]) for k in ("immissione", "prelievo")} for c in CATEGORIE}

        def applica(fatt):
            for c in CATEGORIE:
                for k in ("immissione", "prelievo"):
                    listino[c][k] = [round(max(v * fatt, passo(c, k, f, v)), 4) for f, v in enumerate(orig[c][k])]
            return strategia.costo_listino(listino, membri)

        if applica(0.0) < costo - riduzione:
            for _ in range(30):
                mid = (f_lo + f_hi) / 2
                if applica(mid) > costo - riduzione:
                    f_hi = mid
                else:
                    f_lo = mid
            applica(f_hi)
    out["premi_mese_dopo"] = round(strategia.costo_listino(listino, membri) / giorni * gm, 2)
