"""Semaforo di cassa (verde, giallo, arancione, rosso con isteresi), spendibile del turno e budget a impegni
per offerte e campagne. Usati con USA_CRISI (e da sociale puntuale e furto)."""
from __future__ import annotations

import logging

from cer import config, mercato
from cer.cassa.comune import cassa_eur, fido_eur, pavimento, stato, ultimo_turno
from cer.cassa.previsione import previsione
from cer.comuni import come_dict, come_lista, data, numero
from cer.sociale.minimo import sociale_minimo

log = logging.getLogger("cassa")
LIVELLI = ("verde", "giallo", "arancione", "rosso")


def _riserva(prev: dict, obs, ctx) -> float:
    cfg = config.da_contesto(ctx)
    r = max(cfg.RISERVA_MIN_EUR, cfg.RISERVA_METEO * numero(come_dict(prev).get("acconto_mese")))
    if ultimo_turno(obs, ctx):
        r = min(r, cfg.SOCIALE_ULTIMO_MARGINE_EUR)
    return r


def _margini(prev: dict, n: int = 2) -> list[float]:
    return [x["prudente"] - x["pavimento"] for x in come_lista(come_dict(prev).get("saldi"))[:n]]


def semaforo(obs: dict, ctx: dict) -> dict:
    """{"livello": "verde"|"giallo"|"arancione"|"rosso", "pavimento": eur, "riserva": eur,
        "tetto_premi": eur premi del mese ammessi o None, "budget_impegni": eur per bonus/campagne,
        "sociale_ammesso": "pieno"|"base"|"minimo", "spendibile": eur}"""
    try:
        return _semaforo(obs if isinstance(obs, dict) else {}, ctx if isinstance(ctx, dict) else {})
    except Exception:  # noqa: BLE001
        log.exception("cassa: semaforo fallito")
        return {"livello": "giallo", "pavimento": 0.0, "riserva": config.da_contesto(ctx).RISERVA_MIN_EUR, "tetto_premi": None,
                "budget_impegni": 0.0, "sociale_ammesso": "minimo", "spendibile": 0.0}


def _semaforo(obs, ctx) -> dict:
    cfg = config.da_contesto(ctx)
    prev = ctx.get("previsione") if isinstance(ctx.get("previsione"), dict) and ctx.get("previsione") else None
    if prev is None:
        prev = previsione(obs, ctx)
    cassa0 = cassa_eur(obs)
    fido = fido_eur(obs, ctx)
    riserva = _riserva(prev, obs, ctx)
    marg = _margini(prev) or [cassa0 - pavimento(ctx, data(obs.get("tick_start")))]
    m = min(marg)
    if m >= riserva:
        grezzo = 0
    elif m >= 0:
        grezzo = 1
    else:
        grezzo = 2
    minima = min([cassa0] + [x["prudente"] for x in come_lista(prev.get("saldi"))[:2]])
    if cassa0 < -cfg.CRISI_ROSSO_FIDO * fido or minima < -0.8 * fido:
        grezzo = 3

    # isteresi: si peggiora subito, si migliora solo dopo due turni buoni di fila
    st = stato(ctx)
    tick = obs.get("tick")
    sem = st.get("sem") if isinstance(st.get("sem"), dict) else {}
    if sem.get("tick") == tick:      # ricalcolo nello stesso turno: si riparte dallo stato del turno prima
        sem = come_dict(sem.get("prima"))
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
    pav = pavimento(ctx, data(obs.get("tick_start")))
    acc = numero(prev.get("acconto_mese"))
    tetto = None
    if nome == "rosso":
        tetto = cfg.CRISI_PREMI_ROSSO * acc
    elif acc > 0:
        ts = data(obs.get("tick_start"))
        inverno = bool(ts and ts.month < 3) or ctx.get("fase") == "presa"
        tetto = (cfg.PREMI_SU_ACCONTO_INVERNO if inverno else cfg.PREMI_SU_ACCONTO) * acc
    sociale = "minimo" if nome in ("arancione", "rosso") or cassa0 < 0 else ("pieno" if nome == "verde" else "base")
    out = {"livello": nome, "pavimento": pav, "riserva": round(riserva, 2), "tetto_premi": tetto,
           "sociale_ammesso": sociale, "margine": round(m, 2), "minima_prudente": round(minima, 2),
           "acconto_mese": round(acc, 2), "margini": [round(x, 2) for x in marg]}
    out["spendibile"] = round(_spendibile(obs, ctx, out, prev, rosso=True), 2)
    out["budget_impegni"] = round(_budget_da_previsione(obs, ctx, out, prev), 2)
    return out


def _rosso_ammesso(ctx, prev) -> bool:
    """Il rosso a inizio anno solo se, nello scenario prudente, la cassa torna sopra zero all'ultimo saldo entro
    PONTE_FINO_AL. Si controlla solo quando quel saldo è fra i due prossimi (prima non lo si vede bene)."""
    saldi = come_lista(come_dict(prev).get("saldi"))[:3]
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
    cfg = config.da_contesto(ctx)
    cassa0 = cassa_eur(obs)
    ammesso = rosso and _rosso_ammesso(ctx, prev)
    pav = numero(come_dict(sem).get("pavimento"), -1e7, 0.0) if ammesso else 0.0
    minimo = sociale_minimo(obs)
    p2 = previsione(obs, ctx, sociale_turno=minimo)
    if ultimo_turno(obs, ctx):
        dopo = p2.get("dopo_ultimo_saldo_base")
        lim = cassa0 - minimo - cfg.SOCIALE_ULTIMO_MARGINE_EUR
        return min(lim, numero(dopo, -1e9, 1e9)) if dopo is not None else lim
    a = cassa0 - minimo - pav - cfg.RISERVA_MIN_EUR
    marg = [x["prudente"] - (x["pavimento"] if ammesso else max(0.0, x["pavimento"]))
            for x in come_lista(p2.get("saldi"))[:2]]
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
            sem = {"pavimento": pavimento(ctx, data(obs.get("tick_start"))), "riserva": _riserva(prev, obs, ctx)}
        return _spendibile(obs, ctx, sem, prev, rosso)
    except Exception:  # noqa: BLE001
        log.exception("cassa: spendibile fallito")
        return min(0.0, cassa_eur(obs if isinstance(obs, dict) else {}))


def _budget_da_previsione(obs, ctx, sem, prev) -> float:
    """Budget di bonus (in tre rate) che tiene la cassa prevista prudente sopra il pavimento a ogni saldo."""
    cfg = config.da_contesto(ctx)
    livello = come_dict(sem).get("livello")
    max_n = int(numero(come_dict(come_dict(obs).get("limits")).get("max_offerte", come_dict(ctx.get("limiti")).get("max_offerte")), 0, 1000))
    if livello in ("arancione", "rosso"):
        # solo offerte che si pagano da sole (bonus entro la quota d'ingresso): peso nello zaino bonus + quota
        return 2 * cfg.QUOTA_INGRESSO_EUR * min(max_n, 10)
    saldi = come_lista(come_dict(prev).get("saldi"))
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
    bonus_max = numero(come_dict(come_dict(obs).get("limits")).get("bonus_max_eur"), 0, 1e5)
    return min(b, (bonus_max + cfg.QUOTA_INGRESSO_EUR) * max_n)


def budget_offerte(obs: dict, a, par: dict, membri, listino, soc: float, perm_costo: float, ctx: dict) -> float:
    """Budget a impegni per offerte e campagne (B7): previsione rifatta con il listino deciso e il sociale del
    turno; le rate delle nuove offerte (tutte accettate) non portano la cassa prudente sotto il pavimento.
    I premi si pagano col saldo: non si tolgono dalla cassa di oggi."""
    try:
        giorni = max(numero(getattr(a, "giorni", 1.0), 1.0, 400.0, 1.0), 1.0)
        pre_g = mercato.costo_listino(listino, membri) / giorni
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
