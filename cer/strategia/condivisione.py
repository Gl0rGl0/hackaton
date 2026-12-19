"""Strategia "condivisione" (USA_CONDIVISIONE): un solo obiettivo, l'energia condivisa, senza avvicinare il fido.

    equilibrio        immessa / prelevata dei membri nelle ore di sole: ~1 = mix giusto fra chi produce e chi consuma
    fase automatica   sopra EQUILIBRIO_MAX servono consumatori, sotto EQUILIBRIO_MIN produttori
    priorità          sopravvivenza (cassa sotto la guardia) | mantenimento (mix giusto, cassa da sopravvivenza)
                      | crescita (reclutare)
    pavimento         nessuna voce sotto la media del mercato, solo dove la nostra energia si condivide e mai oltre
                      quanto il kWh condiviso rende; dopo si riapplicano tetto di spesa e regola del 55% imprese
    mantenimento      offerte al QUOTA_OFFERTE_MANTENIMENTO del budget, il resto a chi c'è dentro: permanenza
                      come il mercato e voci preziose a PAVIMENTO_MANTENIMENTO x mercato, entro il valore del kWh

Le politiche (tetti_con_pavimento, budget_con_priorita) si compongono in politiche.CONDIVISIONE. Quello che serve a
decide (permanenza, info) passa nel contesto del turno, ctx["condivisione"].
"""
from __future__ import annotations

import copy

from cer import config
from cer.cassa.comune import cassa_eur, fido_eur
from cer.comuni import CATEGORIE, FASCE, _d, limite, numero
from cer.listino import base as listino_base
from cer.mercato import costo_listino, listini_concorrenti
from cer.offerte import base as offerte_base

ORE_SOLE = (2, 3)        # fasce 8-12 e 12-16
PRIORITA = ("auto", "crescita", "mantenimento")


def _stato(ctx) -> dict:
    """Stato del turno per decide (permanenza, info). Rifatto a ogni chiamata di decide."""
    if not isinstance(ctx, dict):
        return {}
    return ctx.setdefault("condivisione", {})


def equilibrio(a) -> float | None:
    """Immessa / prelevata dei nostri membri nelle ore di sole (None se non c'è prelievo)."""
    imm = sum(a.imm_f[f] for f in ORE_SOLE)
    pre = sum(a.pre_f[f] for f in ORE_SOLE)
    return imm / pre if pre > 0 else None


def fase_da_equilibrio(a, par: dict, ctx) -> dict:
    """Con fase "auto" la fase segue l'equilibrio: troppi produttori -> consumatori, troppi consumatori -> produttori,
    in mezzo resta "auto" (il codice pesa le due parti col valore marginale)."""
    if par.get("fase") != "auto":
        return par
    cfg = config.da_contesto(ctx)
    eq = equilibrio(a)
    out = dict(par)
    if eq is not None and eq > cfg.EQUILIBRIO_MAX:
        out["fase"] = "consumatori"
    elif eq is not None and eq < cfg.EQUILIBRIO_MIN:
        out["fase"] = "produttori"
    _stato(ctx)["equilibrio"] = {"immessa_su_prelevata_sole": round(eq, 3) if eq is not None else None,
                                 "fase": out["fase"]}
    return out


def scegli_priorita(a, obs, par: dict, ctx) -> str:
    cfg = config.da_contesto(ctx)
    cassa, fido = cassa_eur(obs), fido_eur(obs, ctx)
    eq = equilibrio(a)
    if cassa < -cfg.GUARDIA_FIDO * fido:
        auto = scelta = "sopravvivenza"   # vale qualunque cosa chieda Gemini
    else:
        mix_ok = eq is not None and cfg.EQUILIBRIO_MIN <= eq <= cfg.EQUILIBRIO_MAX
        auto = "mantenimento" if mix_ok and cassa < cfg.SOGLIA_SCALA_EUR else "crescita"
        scelta = par.get("priorita") if par.get("priorita") in ("crescita", "mantenimento") else auto
    _stato(ctx)["priorita"] = {"scelta": scelta, "auto": auto, "cassa": round(cassa, 2),
                               "equilibrio": round(eq, 3) if eq is not None else None}
    return scelta


def pavimento_mercato(listino, a, obs, membri, par, perm_costo, info, ctx) -> None:
    cfg = config.da_contesto(ctx)
    if cassa_eur(obs) < -cfg.GUARDIA_FIDO * fido_eur(obs, ctx):
        info["pavimento"] = "sospeso (cassa)"
        return
    conc = [l for _, l, _ in listini_concorrenti(obs, _d(obs.get("cer")).get("id"))]
    if not conc:
        return
    quota = numero(par.get("pavimento_mercato", cfg.PAVIMENTO_MERCATO), 0.8, 1.3)
    hi = numero(limite(obs, "listino_max_eur_kwh", 0.3))
    alzate = 0
    for cat in CATEGORIE:
        for k, m in (("immissione", a.m_imm), ("prelievo", a.m_pre)):
            for f in range(FASCE):
                if m[f] < cfg.M_MINIMA_PAVIMENTO:
                    continue
                p = round(min(hi, a.tariffa * m[f], quota * sum(l[cat][k][f] for l in conc) / len(conc)), 4)
                if listino[cat][k][f] < p:
                    listino[cat][k][f] = p
                    alzate += 1
    info["pavimento"] = alzate
    if alzate:
        listino_base.applica_tetti(listino, a, obs, membri, par, perm_costo, info, ctx)


def mantieni(listino, a, obs, membri, ctx, budget_libero: float) -> float:
    """Voci preziose (m >= M_PREZIOSA, kWh dei membri > 0) a PAVIMENTO_MANTENIMENTO x mercato, mai oltre il valore
    del kWh, entro budget_libero. Ritorna la spesa del turno."""
    cfg = config.da_contesto(ctx)
    conc = [l for _, l, _ in listini_concorrenti(obs, _d(obs.get("cer")).get("id"))]
    if not conc or budget_libero <= 0:
        return 0.0
    hi = numero(limite(obs, "listino_max_eur_kwh", 0.3))
    prima = copy.deepcopy(listino)
    kwh = {c: {"immissione": [0.0] * FASCE, "prelievo": [0.0] * FASCE} for c in CATEGORIE}
    for mb in membri:
        for f in range(FASCE):
            kwh[mb["cat"]]["immissione"][f] += mb["imm"][f]
            kwh[mb["cat"]]["prelievo"][f] += mb["pre"][f]
    for cat in CATEGORIE:
        for k, m in (("immissione", a.m_imm), ("prelievo", a.m_pre)):
            for f in range(FASCE):
                if m[f] < cfg.M_PREZIOSA or kwh[cat][k][f] <= 0:
                    continue
                obiettivo = round(min(hi, a.tariffa * m[f],
                                      cfg.PAVIMENTO_MANTENIMENTO * sum(l[cat][k][f] for l in conc) / len(conc)), 4)
                listino[cat][k][f] = max(listino[cat][k][f], obiettivo)
    extra = costo_listino(listino, membri) - costo_listino(prima, membri)
    if extra > budget_libero:  # oltre il budget: si alza solo in proporzione
        f = budget_libero / extra
        for cat in CATEGORIE:
            for k in ("immissione", "prelievo"):
                listino[cat][k] = [round(p + (n - p) * f, 4) for p, n in zip(prima[cat][k], listino[cat][k])]
        extra = budget_libero
    return extra


# ------------------------------------------------------------------ politiche

def tetti_con_pavimento(listino, a, obs, membri, par, perm_costo, info, ctx) -> None:
    """Tetti della manche 1, poi il pavimento di mercato (che riapplica i tetti se alza qualcosa)."""
    listino_base.applica_tetti(listino, a, obs, membri, par, perm_costo, info, ctx)
    pavimento_mercato(listino, a, obs, membri, par, perm_costo, info, ctx)


def budget_con_priorita(obs, a, par, membri, listino, soc, perm_costo, ctx) -> float:
    """Budget delle offerte secondo la priorità; in mantenimento il resto va a chi c'è dentro (listino e
    permanenza: la permanenza nuova passa a decide in ctx["condivisione"]["permanenza"])."""
    st = _stato(ctx)
    budget = offerte_base.budget(obs, a, par, membri, listino, soc, perm_costo, ctx)
    priorita = scegli_priorita(a, obs, par, ctx)
    cfg = config.da_contesto(ctx)
    if priorita == "sopravvivenza":
        return budget * cfg.QUOTA_OFFERTE_SOPRAVVIVENZA
    if priorita != "mantenimento":
        return budget
    libero = budget * (1 - cfg.QUOTA_OFFERTE_MANTENIMENTO)
    budget -= libero
    perm = par["permanenza_eur_mese"]
    conc_perm = [pc["non_impresa"] for _, _, pc in listini_concorrenti(obs, _d(obs.get("cer")).get("id"))]
    perm_mercato = min(2.0, sum(conc_perm) / len(conc_perm)) if conc_perm else perm
    if perm_mercato > perm:
        costo_perm = (perm_mercato - perm) * a.giorni / 30.4 * len(a.membri)
        if costo_perm <= libero:
            st["permanenza"] = round(perm_mercato, 2)
            libero -= costo_perm
    spesa = mantieni(listino, a, obs, membri, ctx, libero)
    info: dict = {}
    entrata = a.tariffa * sum(a.cond_f) * (a.giorni * 24 / max(a.ore_osservate, 1))
    listino_base.tetto_imprese(listino, a, obs, membri, info, entrata)  # la regola legale vince sempre
    st["mantenimento"] = {"spesa_turno": round(spesa, 2), "budget": round(libero + spesa, 2), **info}
    return budget
