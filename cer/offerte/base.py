"""Offerte di base (manche 1): filtro deterministico dei candidati, stima dell'energia condivisa che porterebbero,
bonus come quota del margine atteso, scelta a zaino (ottimizza.py) entro il budget del turno."""
from __future__ import annotations

from datetime import date

from cer.cassa.disponibile import disponibile
from cer.comuni import FASCE, _d, data, limite, numero
from cer.mercato import (FRAZIONE_IMMESSA, GESTIONE_PER_MEMBRO, ORIZZONTE_MAX, PR_FOTOVOLTAICO, PROFILO_CONSUMO,
                         candidati_puliti, costo_listino, listini_concorrenti, profili_tipo, solare_fasce,
                         valore_listino)
from cer.offerte import ottimizza
from cer.osservazione.analisi import PRODUTTORI

QUOTA_INGRESSO = 20.0           # trattata come costo, per prudenza (nella prova risultava entrata)
SCONTO_DICHIARAZIONI = 0.8      # i candidati gonfiano kWp e consumi
P_ACCETTA_LIBERO = 0.35
P_ACCETTA_ALTRA_CER = 0.08
QUOTA_BONUS = 0.3               # bonus = quota del margine atteso
QUOTA_BUDGET_OFFERTE = 0.35


def scegli(a, obs, membri, listino, par, budget, fase2: bool, ctx: dict | None = None) -> tuple[list[dict], dict]:
    inizio = data(obs.get("tick_start")) or date.min
    solare = solare_fasce(obs)
    if sum(solare) <= 0:
        solare = [x * a.giorni for x in a.kwh_per_kwp_f]
    profili = profili_tipo(a, membri)
    listini_conc = {i: l for i, l, _ in listini_concorrenti(obs, _d(obs.get("cer")).get("id"))}
    peso_cons = 1.0 if fase2 else par["peso_consumatori"]
    orizzonte = max(min(a.turni_rimasti - 1, ORIZZONTE_MAX), 0)
    bonus_max = numero(limite(obs, "bonus_max_eur", 0.0))
    max_n = int(numero(limite(obs, "max_offerte", 0)))
    gia = {m["id"] for m in a.membri}

    voci, dettagli, uso, scartati = [], {}, {}, {"bloccati": 0, "altre_cer": 0, "senza_valore": 0}
    per_tipo: dict = {}
    for c in candidati_puliti(obs):
        if c["id"] in gia:
            continue
        libero = data(c["libero_dal"])
        if libero and libero > inizio:          # permanenza minima ancora attiva altrove
            scartati["bloccati"] += 1
            continue
        if c["cer_attuale"] and not par["altre_cer"]:
            scartati["altre_cer"] += 1
            continue
        produttore = c["tipo"] in PRODUTTORI and c["kwp"] > 0
        imm = [0.0] * FASCE
        if produttore:
            kwp = c["kwp"] * SCONTO_DICHIARAZIONI
            fr = FRAZIONE_IMMESSA.get(c["tipo"], 0.6)
            imm = [kwp * solare[f] * PR_FOTOVOLTAICO * fr for f in range(FASCE)]
        consumo = c["consumo_kwh"] * SCONTO_DICHIARAZIONI * a.giorni / 365
        forma = profili.get(c["tipo"], PROFILO_CONSUMO)
        pre = [consumo * forma[f] * (0.6 if produttore else 1.0) for f in range(FASCE)]
        # energia condivisa in più: mai oltre lo spazio libero nella fascia
        sh_imm = [min(imm[f] * a.m_imm[f], a.spazio_imm_f[f]) for f in range(FASCE)]
        sh_pre = [min(pre[f] * a.m_pre[f], a.spazio_pre_f[f]) for f in range(FASCE)]
        condivisa = sum(sh_imm) + sum(sh_pre)
        premio = sum(listino[c["categoria"]]["immissione"][f] * imm[f]
                     + listino[c["categoria"]]["prelievo"][f] * pre[f] for f in range(FASCE))
        margine = a.tariffa * condivisa - premio - GESTIONE_PER_MEMBRO
        if margine * orizzonte < 25 or condivisa < 1:
            scartati["senza_valore"] += 1
            continue
        bonus = round(min(bonus_max, max(20.0, QUOTA_BONUS * margine * orizzonte)), 2)
        if bonus > bonus_max or bonus <= 0:
            continue
        p = P_ACCETTA_ALTRA_CER if c["cer_attuale"] else P_ACCETTA_LIBERO
        lc = listini_conc.get(c["cer_attuale"])
        if lc is not None:  # più conveniente della sua CER attuale? allora più probabile
            v_lui = valore_listino(lc, c["categoria"], imm, pre)
            if premio > 1.2 * v_lui:
                p *= 1.5
        p = min(p * (1 + bonus / 300), 0.9)
        peso = 1.0 if produttore else peso_cons
        valore = p * condivisa * orizzonte * peso   # kWh condivisi attesi
        pt = per_tipo.setdefault(c["tipo"], [0, 0.0])
        pt[0] += 1
        pt[1] += condivisa
        voci.append((c["id"], valore, bonus + QUOTA_INGRESSO))
        uso[c["id"]] = [p * x for x in sh_imm + sh_pre]
        dettagli[c["id"]] = {"bonus": bonus, "tipo": c["tipo"], "kwh": round(condivisa), "p": round(p, 2)}

    scelti, metodo = ottimizza.zaino(voci, budget, max_n, uso, a.spazio_imm_f + a.spazio_pre_f)
    giorni = max(a.giorni, 1.0)
    per_tipo = {t: {"candidati_utili": n, "kwh_condivisi_in_piu_al_giorno": round(k / n / giorni, 1),
                    "offerte": sum(1 for cid in scelti if dettagli[cid]["tipo"] == t)} for t, (n, k) in per_tipo.items()}
    offerte = [{"candidate_id": cid, "bonus_eur": dettagli[cid]["bonus"]} for cid in scelti]
    return offerte, {"metodo": metodo, "valutati": len(voci), "scartati": scartati,
                     "scelti": [dict(id=cid, **dettagli[cid]) for cid in scelti], "per_tipo": per_tipo}


def budget(obs, a, par, membri, listino, soc, perm_costo, ctx: dict | None = None) -> float:
    """Budget per bonus (e campagne) del turno: una quota del disponibile dopo sociale, permanenza e listino.
    (Con USA_CRISI la strategia usa invece cassa.budget_offerte, il budget a impegni.)"""
    budget = max(0.0, disponibile(obs) - soc - perm_costo - costo_listino(listino, membri))
    return min(budget * QUOTA_BUDGET_OFFERTE * (0.6 + 0.8 * par["aggressivita"]), budget)
