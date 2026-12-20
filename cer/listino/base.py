"""Listino di base (manche 1): prezzo per fascia = k × tariffa × valore marginale del kWh, mai sopra quello che
il kWh condiviso rende; k scelto per categoria massimizzando il margine atteso con la probabilità che ogni membro
resti (confronto col listino delle altre CER): è qui che sta la retention. Poi l'ammorbidimento (calo massimo
per turno) e i tetti di spesa (quota dell'incentivo atteso, cassa, regola del 55% per le imprese)."""
from __future__ import annotations

import math

from cer import config
from cer.cassa.disponibile import disponibile
from cer.comuni import CATEGORIE, FASCE, come_dict, come_lista, limite, numero
from cer.mercato import ORIZZONTE_MAX, costo_listino, listini_concorrenti, valore_listino

GIORNO = (2, 3)  # fasce 8-12 e 12-16 (usate dai vecchi parametri)
SERA = (4, 5)
MARGINE_RETENTION = 1.15        # per restare (stima) serve valere almeno il 15% più del concorrente
P_RESTA_SICURO, P_RESTA_MIN = 0.97, 0.15
TETTO_IMPRESE_SICUREZZA = 0.85
SOGLIA_CONDIVISIONE = 0.55
CALO_MAX_LISTINO = 0.75         # nuovo prezzo >= 75% del precedente (prima dei tetti di spesa)


def _p_resta(v_nostro: float, v_conc: float, bloccato: bool) -> float:
    if bloccato or v_conc <= 1e-6 or v_nostro >= MARGINE_RETENTION * v_conc:
        return P_RESTA_SICURO
    r = max(v_nostro, 0.0) / (MARGINE_RETENTION * v_conc)
    return max(P_RESTA_MIN, P_RESTA_SICURO * r ** 3)


def _scegli_k(membri, cat, canale, cap, listino, concorrenti, perm, a, k_max, k_min=0.0, peso_inc=0.0):
    """k in [k_min, k_max] che massimizza il margine atteso della categoria su questo canale."""
    altro = "prelievo" if canale == "immissione" else "immissione"
    mesi = a.giorni / 30.4
    gruppo = [m for m in membri if m["categoria"] == cat and sum(m[canale]) > 0.5]
    if max(cap) <= 1e-6:
        return k_min, []
    if not gruppo:  # nessun dato (primo turno): via di mezzo
        return (k_min + k_max) / 2 if canale == "immissione" else k_min, []
    orizzonte = min(a.turni_rimasti, ORIZZONTE_MAX)
    valore_kwh = a.tariffa * (1 + peso_inc)
    migliore, rischio_migliore, best = k_min, [], -math.inf
    passi = 20
    for i in range(passi + 1):
        k = k_min + (k_max - k_min) * i / passi
        prezzi = [k * c for c in cap]
        tot, rischio = 0.0, []
        for m in gruppo:
            kwh = m[canale]
            altri = sum(listino[cat][altro][f] * m[altro][f] for f in range(FASCE))
            v_nostro = sum(prezzi[f] * kwh[f] for f in range(FASCE)) + altri + perm * mesi
            v_conc = max((valore_listino(l, cat, m["immissione"], m["prelievo"]) + pc[cat] * mesi for _, l, pc in concorrenti),
                         default=0.0)
            # il kWh condiviso vale la tariffa più un peso per il punteggio incentivo (20% del totale)
            margine = sum((valore_kwh * (a.marginale_immissione if canale == "immissione" else a.marginale_prelievo)[f] - prezzi[f]) * kwh[f]
                          for f in range(FASCE))
            p = _p_resta(v_nostro, v_conc, m["bloccato"])
            # questo turno il membro c'è comunque; dal prossimo resta con probabilità p
            tot += margine + p * margine * (orizzonte - 1)
            if p < 0.9 and margine > 0:
                rischio.append(m["id"])
        if tot > best + 1e-9:
            best, migliore, rischio_migliore = tot, k, rischio
    return migliore, rischio_migliore


def costruisci_listino(a, obs, membri, par, ctx: dict | None = None) -> tuple[dict, dict]:
    cfg = config.da_contesto(ctx)
    if cfg.USA_APERTURA or cfg.USA_METEO:
        from cer.listino import prezzi  # C3 media mobile dei valori marginali, C2 scenari meteo (copia di a, l'originale resta)
        a = prezzi.marginali_listino(a, membri, ctx)
    hi = numero(limite(obs, "listino_max_eur_kwh", 0.3))
    agg = par["aggressivita"]
    k_max = 0.55 + 0.35 * agg  # mai oltre il 90% di quello che il kWh condiviso rende
    cap_imm = [min(hi, a.tariffa * a.marginale_immissione[f]) for f in range(FASCE)]
    cap_pre = [min(hi, a.tariffa * a.marginale_prelievo[f]) for f in range(FASCE)]

    fase2 = par["fase"] == "consumatori" or (
        par["fase"] == "auto" and sum(a.marginale_prelievo[f] for f in GIORNO) / len(GIORNO) > 0.15)
    if par["fase"] == "produttori":
        cap_pre = [c * 0.3 for c in cap_pre]

    listino = {c: {"immissione": [0.0] * FASCE, "prelievo": [0.0] * FASCE} for c in CATEGORIE}
    concorrenti = listini_concorrenti(obs, come_dict(obs.get("cer")).get("id"))
    perm = par["permanenza_eur_mese"]
    info = {"k_imm": {}, "k_pre": {}, "a_rischio": [], "fase2": fase2}
    for cat in CATEGORIE:
        k, rischio = _scegli_k(membri, cat, "immissione", cap_imm, listino, concorrenti, perm, a, k_max,
                               k_min=0.35 if agg >= 0.5 else 0.2, peso_inc=par["peso_incentivo"])
        listino[cat]["immissione"] = [round(k * c, 4) for c in cap_imm]
        info["k_imm"][cat] = round(k, 3)
        info["a_rischio"] += rischio
    for cat in CATEGORIE:
        k, rischio = _scegli_k(membri, cat, "prelievo", cap_pre, listino, concorrenti, perm, a, k_max,
                               k_min=0.5 if fase2 else 0.0, peso_inc=par["peso_incentivo"])
        listino[cat]["prelievo"] = [round(k * c, 4) for c in cap_pre]
        info["k_pre"][cat] = round(k, 3)
        info["a_rischio"] += rischio
    return listino, info


def ammorbidisci(listino, obs) -> None:
    """Il listino non scende più del 25% a turno (salvo i tetti dopo): tagli bruschi costano fiducia."""
    prima = come_dict(come_dict(obs.get("cer")).get("listino"))
    hi = numero(limite(obs, "listino_max_eur_kwh", 0.3))
    for cat in CATEGORIE:
        for k in ("immissione", "prelievo"):
            vecchio = (come_lista(come_dict(prima.get(cat)).get(k)) + [0.0] * FASCE)[:FASCE]
            listino[cat][k] = [round(min(hi, max(v, CALO_MAX_LISTINO * numero(o, 0, hi))), 4)
                               for v, o in zip(listino[cat][k], vecchio)]


def _scala(listino, cat, fattore):
    for k in ("immissione", "prelievo"):
        listino[cat][k] = [round(v * fattore, 4) for v in listino[cat][k]]


def applica_tetti(listino, a, obs, membri, par, perm_costo, info, ctx: dict | None = None,
                  disp: float | None = None, quota_max: float | None = None, imprese_anno: bool = False) -> None:
    """Tetto di spesa per turno e tetto premi imprese (regola del 55%).
    disp: quanto si può spendere oltre l'entrata (default: disponibile della manche 1); quota_max: tetto alla
    quota dell'incentivo atteso girata ai membri (default: nessuno oltre 0,6 + 0,25 × aggressività)."""
    entrata = a.tariffa * sum(a.condivisa_per_fascia) * (a.giorni * 24 / max(a.ore_osservate, 1))
    agg = par["aggressivita"]
    quota = 0.6 + 0.25 * agg                           # parte dell'incentivo atteso che si può girare ai membri
    if quota_max is not None:
        quota = min(quota, quota_max)
    cassa_turno = max(0.0, disponibile(obs) if disp is None else disp) * (0.15 + 0.15 * agg)
    tetto = max(0.0, min(quota * entrata, entrata - perm_costo + cassa_turno))
    costo = costo_listino(listino, membri)
    info["entrata_attesa"] = round(entrata, 2)
    if costo > tetto and costo > 0:
        f = tetto / costo
        for cat in CATEGORIE:
            _scala(listino, cat, f)
        info["tetto_spesa"] = round(f, 3)

    # imprese: premi fino a incentivo * min(1, 0,55 * immessa / condivisa), verificato a fine anno
    ytd = come_dict(come_dict(obs.get("cer")).get("year_to_date"))
    inc = numero(ytd.get("incentivo_maturato")) + entrata
    imm = numero(ytd.get("energia_immessa_kwh")) + sum(a.immessa_per_fascia)
    cond = numero(ytd.get("energia_condivisa_kwh")) + sum(a.condivisa_per_fascia)
    tetto_imp = inc * min(1.0, SOGLIA_CONDIVISIONE * imm / cond) if cond > 0 else inc
    spazio = TETTO_IMPRESE_SICUREZZA * tetto_imp - numero(ytd.get("pagato_imprese"))
    if imprese_anno:
        # finale: il tetto si verifica a fine anno, non a ogni turno. Incentivo proiettato a fine anno con
        # l'entrata di questo turno, spazio rimasto diviso sui turni che restano (al più 1,5 volte la media)
        rimasti = max(1, a.turni_rimasti)
        inc_anno = numero(ytd.get("incentivo_maturato")) + entrata * rimasti
        tetto_anno = inc_anno * min(1.0, SOGLIA_CONDIVISIONE * imm / cond) if cond > 0 else inc_anno
        resto = TETTO_IMPRESE_SICUREZZA * tetto_anno - numero(ytd.get("pagato_imprese"))
        spazio = max(spazio, 1.5 * resto / rimasti) if resto > 0 else min(spazio, 0.0)
    costo_imp = costo_listino(listino, membri, "impresa")
    if costo_imp > max(spazio, 0.0):
        f = max(spazio, 0.0) / costo_imp
        _scala(listino, "impresa", f)
        info["tetto_imprese"] = round(f, 3)
    info["spazio_imprese"] = round(spazio, 2)
