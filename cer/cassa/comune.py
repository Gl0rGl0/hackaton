"""Utilità di cassa condivise: cassa e fido dell'osservazione, calendario dei turni, fine mese, pavimento del ponte
di inizio anno, incentivo atteso del turno, memoria di cassa nel contesto."""
from __future__ import annotations

import calendar
from datetime import date, timedelta

from cer import config
from cer.comuni import CATEGORIE, FASCE, come_dict, come_lista, data, numero


def stato(ctx) -> dict:
    if not isinstance(ctx, dict):
        return {}
    st = ctx.get("stato")
    if not isinstance(st, dict):
        st = ctx["stato"] = {}
    c = st.get("cassa")
    if not isinstance(c, dict):
        c = st["cassa"] = {"bonus": {}, "ytd": {}, "tassi": {}, "sem": {}}
    return c


def fine_mese(d: date) -> date:
    return d.replace(day=calendar.monthrange(d.year, d.month)[1])


def giorni_mese(d: date) -> int:
    return calendar.monthrange(d.year, d.month)[1]


def cassa_eur(obs) -> float:
    return numero(come_dict(come_dict(obs).get("cer")).get("cash_cents"), -1e12, 1e12) / 100


def fido_eur(obs, ctx) -> float:
    lim = come_dict(come_dict(ctx).get("limiti"))
    v = come_dict(come_dict(obs).get("limits")).get("fido_eur", lim.get("fido_eur"))
    if v is None:
        v = come_dict(come_dict(come_dict(ctx).get("match_start")).get("limits")).get("fido_eur")
    return numero(v, 0.0, 1e7, 7500.0) if v is not None else 7500.0


def n_ticks(obs, ctx) -> int:
    n = numero(come_dict(obs).get("n_ticks"), 1, 10000, 0)
    if not n:
        n = numero(come_dict(come_dict(ctx).get("match_start")).get("n_ticks"), 1, 10000, 0)
    return int(n) if n else 0


def ultimo_turno(obs, ctx) -> bool:
    n = n_ticks(obs, ctx)
    return bool(n) and int(numero(come_dict(obs).get("tick"), 0, 10000)) >= n - 1


def calendario(obs, ctx) -> list[tuple[int, date, date]]:
    """Turni dal corrente all'ultimo: (tick, inizio, fine). Da match_start se c'è, altrimenti sintetici."""
    tick = int(numero(come_dict(obs).get("tick"), 0, 10000))
    n = n_ticks(obs, ctx)
    out = []
    for c in come_lista(come_dict(come_dict(ctx).get("match_start")).get("calendar")):
        c = come_dict(c)
        t, s, e = c.get("tick"), data(c.get("from")), data(c.get("to"))
        if isinstance(t, int) and not isinstance(t, bool) and s and e and e >= s and t >= tick:
            out.append((t, s, e))
    out.sort()
    s, e = data(come_dict(obs).get("tick_start")), data(come_dict(obs).get("tick_end"))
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


def fine_mesi(s: date, e: date) -> list[date]:
    out, d = [], fine_mese(s)
    while d <= e:
        out.append(d)
        d = fine_mese(d + timedelta(days=1))
    return out


def pavimento(ctx, giorno: date | None) -> float:
    """−PONTE_FIDO_INIZIO_EUR fino a PONTE_FINO_AL (mese-giorno, nell'anno della partita), poi zero."""
    cfg = config.da_contesto(ctx)
    if giorno is None:
        return 0.0
    try:
        m, g = (int(x) for x in str(cfg.PONTE_FINO_AL).split("-")[:2])
        limite = date(giorno.year, m, min(g, calendar.monthrange(giorno.year, m)[1]))
    except (TypeError, ValueError):
        return 0.0
    return -abs(cfg.PONTE_FIDO_INIZIO_EUR) if giorno <= limite else 0.0


def entrata_turno(a) -> float:
    """Incentivo atteso nel turno (stessa formula di listino.base.applica_tetti)."""
    try:
        return max(0.0, a.tariffa * sum(a.condivisa_per_fascia) * (a.giorni * 24 / max(a.ore_osservate, 1)))
    except Exception:  # noqa: BLE001
        return 0.0


def listino_obs(obs) -> dict:
    lst = come_dict(come_dict(obs.get("cer")).get("listino"))
    return {c: {k: [numero(v, 0, 10) for v in (come_lista(come_dict(lst.get(c)).get(k)) + [0.0] * FASCE)[:FASCE]]
                for k in ("immissione", "prelievo")} for c in CATEGORIE}
