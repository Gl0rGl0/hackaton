"""Strategia in codice: listino legato al valore marginale dei kWh, retention, offerte a zaino, sociale.

Flusso di un turno (decide):
  1. analisi.analizza: serie pulite, kWh per fascia, tariffa, valore marginale m_imm / m_pre.
  2. listino: prezzo per fascia = k * tariffa * m (mai sopra quello che il kWh condiviso rende);
     k scelto per categoria massimizzando il margine atteso con la probabilità che ogni membro resti
     (confronto col listino delle altre CER): è qui che sta la retention.
  3. tetti: spesa del listino entro una quota dell'incentivo atteso e della cassa; tetto imprese (regola 55%).
  4. offerte: filtro deterministico + zaino (ottimizza.py).
  5. sociale: minimo legale e una quota in più, a rate.
Gemini (se attivo) sceglie solo i PARAMETRI: vedi applica_proposta.
Nessun testo libero (nota, avvisi, motivo) viene mai letto qui.
"""
from __future__ import annotations

import copy
import math
from datetime import date, timedelta

from cer.osservazione import analisi
from cer import config
from cer.offerte import ottimizza
from cer.osservazione.analisi import CONSUMO_MAX_TIPO, KWP_MAX_TIPO, PRODUTTORI
from cer.sicurezza import CATEGORIE, FASCE, _d, _l, candidati, disponibile, limite, numero, sociale_minimo

GIORNO = (2, 3)  # fasce 8-12 e 12-16 (usate dai vecchi parametri)
SERA = (4, 5)

# ---- parametri che Gemini può spostare (entro questi intervalli) ----
PARAMETRI_DEFAULT = {
    "aggressivita": 0.6,       # 0 prudente, 1 aggressivo: tetto di k e quota di spesa
    "fase": "auto",            # auto | produttori | consumatori
    "peso_consumatori": 0.3,   # peso dei consumatori nelle offerte quando la fase è "produttori"
    "quota_sociale": 0.12,     # quota dell'incentivo al fondo sociale (minimo legale 0,05): il sociale pesa il 25% e rende molto nel punteggio
    "permanenza_eur_mese": 0.5,
    "altre_cer": True,         # offerte anche a chi è in un'altra CER ma ha finito la permanenza minima
    "peso_incentivo": 0.5,     # quanto vale in più un kWh condiviso oltre alla tariffa (punteggio incentivo)
}
INTERVALLI = {
    "aggressivita": (0.0, 1.0),
    "peso_consumatori": (0.0, 1.0),
    "quota_sociale": (0.10, 0.12),
    "permanenza_eur_mese": (0.0, 2.0),
    "peso_incentivo": (0.0, 1.0),
}
FASI = ("auto", "produttori", "consumatori")

# ---- costanti tarate sulla prova del 19/12 ----
GESTIONE_PER_MEMBRO = 0.83      # €/turno
QUOTA_INGRESSO = 20.0           # trattata come costo, per prudenza (nella prova risultava entrata)
PERMANENZA_MIN_GIORNI = 55      # misurata: chi entra resta almeno ~55 giorni
SCONTO_DICHIARAZIONI = 0.8      # i candidati gonfiano kWp e consumi
PR_FOTOVOLTAICO = 0.8           # kWh per kWp per unità di indice solare
FRAZIONE_IMMESSA = {"famiglia_prosumer": 0.6, "pmi_prosumer": 0.45,
                    "piccola_industria": 0.7, "produttore_immissione_totale": 1.0}
PROFILO_CONSUMO = [0.12, 0.13, 0.19, 0.19, 0.18, 0.19]  # di riserva, se non abbiamo membri dello stesso tipo
P_ACCETTA_LIBERO = 0.35
P_ACCETTA_ALTRA_CER = 0.08
ORIZZONTE_MAX = 6               # turni di margine contati per un nuovo membro
QUOTA_BONUS = 0.3               # bonus = quota del margine atteso
QUOTA_BUDGET_OFFERTE = 0.35
MARGINE_RETENTION = 1.15        # per restare (stima) serve valere almeno il 15% più del concorrente
P_RESTA_SICURO, P_RESTA_MIN = 0.97, 0.15
TETTO_IMPRESE_SICUREZZA = 0.85
SOGLIA_CONDIVISIONE = 0.55
CALO_MAX_LISTINO = 0.75         # nuovo prezzo >= 75% del precedente (prima dei tetti di spesa)

_memoria: dict = {}  # tra un turno e l'altro (stesso processo): sole del turno prima, ultima osservazione
SPENTO = config.Config()  # tutti gli interruttori spenti: comportamento del tag manche-1


def _cfg(ctx: dict | None) -> config.Config:
    c = (ctx or {}).get("cfg") if isinstance(ctx, dict) else None
    return c if isinstance(c, config.Config) else SPENTO


# ------------------------------------------------------------------ utilità

def _data(x) -> date | None:
    try:
        return date.fromisoformat(str(x)[:10])
    except (TypeError, ValueError):
        return None


def parametri(p: dict | None = None) -> dict:
    """Parametri validati: qualunque valore strano torna al default."""
    out = dict(PARAMETRI_DEFAULT)
    p = _d(p)
    for k, (lo, hi) in INTERVALLI.items():
        if k in p and not isinstance(p[k], bool) and isinstance(p[k], (int, float)) and math.isfinite(p[k]):
            out[k] = numero(p[k], lo, hi)
    if p.get("fase") in FASI:
        out["fase"] = p["fase"]
    if isinstance(p.get("altre_cer"), bool):
        out["altre_cer"] = p["altre_cer"]
    return out


def candidati_puliti(obs: dict) -> list[dict]:
    """Candidati con valori resi plausibili (usato anche dal riassunto per Gemini). Nessun testo libero."""
    tipi = {t for t in _l(limite(obs, "tipi_candidato", [])) if isinstance(t, str)}
    out = []
    for c in candidati(obs):
        cid, tipo = c.get("id"), c.get("type")
        if not isinstance(cid, str) or not isinstance(tipo, str) or (tipi and tipo not in tipi):
            continue
        kwp = numero(c.get("kwp"))
        consumo = numero(c.get("consumo_annuo_stimato_kwh"))
        attuale = c.get("cer_attuale")
        out.append({
            "id": cid,
            "tipo": tipo,
            "categoria": "impresa" if c.get("category") == "impresa" else "non_impresa",
            # valori assurdi = dato sbagliato, non "candidato enorme"
            "kwp": kwp if kwp <= KWP_MAX_TIPO.get(tipo, 1000.0) else 0.0,
            "consumo_kwh": consumo if consumo <= CONSUMO_MAX_TIPO.get(tipo, 3e6) else 0.0,
            "batteria_kwh": numero(c.get("battery_kwh"), 0, 2000),
            "cer_attuale": attuale if isinstance(attuale, str) and len(attuale) <= 40 else None,
            "libero_dal": str(c.get("libero_dal") or "")[:10],
        })
    return out


def _listini_concorrenti(obs: dict, nostro_id) -> list[tuple[str, dict, dict]]:
    hi = numero(limite(obs, "listino_max_eur_kwh", 0.3))
    out = []
    for x in _l(_d(obs.get("market")).get("cers")):
        x = _d(x)
        if not isinstance(x.get("id"), str) or x.get("id") == nostro_id:
            continue
        lst = {}
        for c in CATEGORIE:
            cat = _d(_d(x.get("listino")).get(c))
            lst[c] = {k: [numero(v, 0, hi) for v in (_l(cat.get(k)) + [0] * FASCE)[:FASCE]]
                      for k in ("immissione", "prelievo")}
        perm = _d(x.get("permanenza"))
        out.append((x["id"], lst, {c: numero(perm.get(f"{c}_eur_mese"), 0, 50) for c in CATEGORIE}))
    return out


def _valore_listino(lst: dict, cat: str, imm: list[float], pre: list[float]) -> float:
    return sum(lst[cat]["immissione"][f] * imm[f] + lst[cat]["prelievo"][f] * pre[f] for f in range(FASCE))


# ------------------------------------------------------------------ listino e retention

def _membri_attesi(a: analisi.Analisi, obs: dict, ctx: dict | None = None) -> list[dict]:
    fine = _data(obs.get("tick_end")) or date.max
    cfg = _cfg(ctx)
    vincolo = cfg.VINCOLO_GIORNI if cfg.USA_APERTURA else PERMANENZA_MIN_GIORNI
    out = []
    for m in a.membri:
        p = a.profili.get(m["id"])
        if p is None:
            continue
        imm, pre = analisi.kwh_turno(p, a.giorni, a.rapporto_solare)
        dal = _data(m.get("since"))
        out.append({
            "id": m["id"], "tipo": str(m.get("type")),
            "cat": "impresa" if m.get("category") == "impresa" else "non_impresa",
            "imm": imm, "pre": pre,
            "bloccato": bool(dal and dal + timedelta(days=vincolo) > fine),
        })
    return out


def _p_resta(v_nostro: float, v_conc: float, bloccato: bool) -> float:
    if bloccato or v_conc <= 1e-6 or v_nostro >= MARGINE_RETENTION * v_conc:
        return P_RESTA_SICURO
    r = max(v_nostro, 0.0) / (MARGINE_RETENTION * v_conc)
    return max(P_RESTA_MIN, P_RESTA_SICURO * r ** 3)


def _scegli_k(membri, cat, canale, cap, listino, concorrenti, perm, a, k_max, k_min=0.0, peso_inc=0.0):
    """k in [k_min, k_max] che massimizza il margine atteso della categoria su questo canale."""
    altro = "prelievo" if canale == "immissione" else "immissione"
    chiave = "imm" if canale == "immissione" else "pre"
    mesi = a.giorni / 30.4
    gruppo = [m for m in membri if m["cat"] == cat and sum(m[chiave]) > 0.5]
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
            kwh = m[chiave]
            altri = sum(listino[cat][altro][f] * m["imm" if altro == "immissione" else "pre"][f] for f in range(FASCE))
            v_nostro = sum(prezzi[f] * kwh[f] for f in range(FASCE)) + altri + perm * mesi
            v_conc = max((_valore_listino(l, cat, m["imm"], m["pre"]) + pc[cat] * mesi for _, l, pc in concorrenti),
                         default=0.0)
            # il kWh condiviso vale la tariffa più un peso per il punteggio incentivo (20% del totale)
            margine = sum((valore_kwh * (a.m_imm if chiave == "imm" else a.m_pre)[f] - prezzi[f]) * kwh[f]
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
    if _cfg(ctx).USA_APERTURA or _cfg(ctx).USA_METEO:
        from cer.listino import prezzi  # C3 media mobile dei valori marginali, C2 scenari meteo (copia di a, l'originale resta)
        a = prezzi.marginali_listino(a, membri, ctx)
    hi = numero(limite(obs, "listino_max_eur_kwh", 0.3))
    agg = par["aggressivita"]
    k_max = 0.55 + 0.35 * agg  # mai oltre il 90% di quello che il kWh condiviso rende
    cap_imm = [min(hi, a.tariffa * a.m_imm[f]) for f in range(FASCE)]
    cap_pre = [min(hi, a.tariffa * a.m_pre[f]) for f in range(FASCE)]

    fase2 = par["fase"] == "consumatori" or (
        par["fase"] == "auto" and sum(a.m_pre[f] for f in GIORNO) / len(GIORNO) > 0.15)
    if par["fase"] == "produttori":
        cap_pre = [c * 0.3 for c in cap_pre]

    listino = {c: {"immissione": [0.0] * FASCE, "prelievo": [0.0] * FASCE} for c in CATEGORIE}
    concorrenti = _listini_concorrenti(obs, _d(obs.get("cer")).get("id"))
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


def _ammorbidisci(listino, obs, _limiti, ctx: dict | None = None) -> None:
    """Il listino non scende più del 25% a turno (salvo i tetti dopo): tagli bruschi costano fiducia."""
    prima = _d(_d(obs.get("cer")).get("listino"))
    hi = numero(limite(obs, "listino_max_eur_kwh", 0.3))
    for cat in CATEGORIE:
        for k in ("immissione", "prelievo"):
            vecchio = (_l(_d(prima.get(cat)).get(k)) + [0.0] * FASCE)[:FASCE]
            listino[cat][k] = [round(min(hi, max(v, CALO_MAX_LISTINO * numero(o, 0, hi))), 4)
                               for v, o in zip(listino[cat][k], vecchio)]


def costo_listino(listino, membri, cat=None) -> float:
    return sum(listino[m["cat"]]["immissione"][f] * m["imm"][f] + listino[m["cat"]]["prelievo"][f] * m["pre"][f]
               for m in membri if cat is None or m["cat"] == cat for f in range(FASCE))


def _scala(listino, cat, fattore):
    for k in ("immissione", "prelievo"):
        listino[cat][k] = [round(v * fattore, 4) for v in listino[cat][k]]


def applica_tetti(listino, a, obs, membri, par, perm_costo, info, ctx: dict | None = None) -> None:
    """Tetto di spesa per turno e tetto premi imprese (regola del 55%)."""
    entrata = a.tariffa * sum(a.cond_f) * (a.giorni * 24 / max(a.ore_osservate, 1))
    agg = par["aggressivita"]
    quota = 0.6 + 0.25 * agg                           # parte dell'incentivo atteso che si può girare ai membri
    cassa_turno = max(0.0, disponibile(obs)) * (0.15 + 0.15 * agg)
    tetto = max(0.0, min(quota * entrata, entrata - perm_costo + cassa_turno))
    costo = costo_listino(listino, membri)
    info["entrata_attesa"] = round(entrata, 2)
    if costo > tetto and costo > 0:
        f = tetto / costo
        for cat in CATEGORIE:
            _scala(listino, cat, f)
        info["tetto_spesa"] = round(f, 3)

    # imprese: premi fino a incentivo * min(1, 0,55 * immessa / condivisa), verificato a fine anno
    ytd = _d(_d(obs.get("cer")).get("year_to_date"))
    inc = numero(ytd.get("incentivo_maturato")) + entrata
    imm = numero(ytd.get("energia_immessa_kwh")) + sum(a.imm_f)
    cond = numero(ytd.get("energia_condivisa_kwh")) + sum(a.cond_f)
    tetto_imp = inc * min(1.0, SOGLIA_CONDIVISIONE * imm / cond) if cond > 0 else inc
    spazio = TETTO_IMPRESE_SICUREZZA * tetto_imp - numero(ytd.get("pagato_imprese"))
    costo_imp = costo_listino(listino, membri, "impresa")
    if costo_imp > max(spazio, 0.0):
        f = max(spazio, 0.0) / costo_imp
        _scala(listino, "impresa", f)
        info["tetto_imprese"] = round(f, 3)
    info["spazio_imprese"] = round(spazio, 2)


# ------------------------------------------------------------------ offerte

def _profili_tipo(a: analisi.Analisi, membri) -> dict[str, list[float]]:
    acc: dict[str, list[float]] = {}
    for m in membri:
        tot = sum(m["pre"])
        if tot > 1:
            v = acc.setdefault(m["tipo"], [0.0] * FASCE)
            for f in range(FASCE):
                v[f] += m["pre"][f] / tot
    return {t: [x / sum(v) for x in v] for t, v in acc.items() if sum(v) > 0}


def _solare_fasce(obs: dict) -> list[float]:
    """Somma dell'indice solare previsto nel turno, per fascia."""
    out = [0.0] * FASCE
    for giorno in _l(_d(obs.get("forecast")).get("indice_solare")):
        for h, v in enumerate(_l(giorno)[:24]):
            x = analisi.valore(v)
            if x is not None and x <= 2:
                out[h // analisi.ORE_FASCIA] += x
    return out


def scegli_offerte(a, obs, membri, listino, par, budget, fase2: bool, ctx: dict | None = None) -> tuple[list[dict], dict]:
    inizio = _data(obs.get("tick_start")) or date.min
    solare = _solare_fasce(obs)
    if sum(solare) <= 0:
        solare = [x * a.giorni for x in a.kwh_per_kwp_f]
    profili = _profili_tipo(a, membri)
    listini_conc = {i: l for i, l, _ in _listini_concorrenti(obs, _d(obs.get("cer")).get("id"))}
    peso_cons = 1.0 if fase2 else par["peso_consumatori"]
    orizzonte = max(min(a.turni_rimasti - 1, ORIZZONTE_MAX), 0)
    bonus_max = numero(limite(obs, "bonus_max_eur", 0.0))
    max_n = int(numero(limite(obs, "max_offerte", 0)))
    gia = {m["id"] for m in a.membri}

    voci, dettagli, uso, scartati = [], {}, {}, {"bloccati": 0, "altre_cer": 0, "senza_valore": 0}
    for c in candidati_puliti(obs):
        if c["id"] in gia:
            continue
        libero = _data(c["libero_dal"])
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
            v_lui = _valore_listino(lc, c["categoria"], imm, pre)
            if premio > 1.2 * v_lui:
                p *= 1.5
        p = min(p * (1 + bonus / 300), 0.9)
        peso = 1.0 if produttore else peso_cons
        valore = p * condivisa * orizzonte * peso   # kWh condivisi attesi
        voci.append((c["id"], valore, bonus + QUOTA_INGRESSO))
        uso[c["id"]] = [p * x for x in sh_imm + sh_pre]
        dettagli[c["id"]] = {"bonus": bonus, "tipo": c["tipo"], "kwh": round(condivisa), "p": round(p, 2)}

    scelti, metodo = ottimizza.zaino(voci, budget, max_n, uso, a.spazio_imm_f + a.spazio_pre_f)
    offerte = [{"candidate_id": cid, "bonus_eur": dettagli[cid]["bonus"]} for cid in scelti]
    return offerte, {"metodo": metodo, "valutati": len(voci), "scartati": scartati,
                     "scelti": [dict(id=cid, **dettagli[cid]) for cid in scelti]}


# ------------------------------------------------------------------ sociale

def sociale(obs: dict, a: analisi.Analisi, par: dict, ctx: dict | None = None) -> float:
    ytd = _d(_d(obs.get("cer")).get("year_to_date"))
    obiettivo = par["quota_sociale"] * numero(ytd.get("incentivo_maturato"))
    extra = max(0.0, obiettivo - numero(ytd.get("sociale")))
    if a.turni_rimasti > 1:
        extra *= 0.5  # a rate: metà del ritardo per turno
    budget = max(0.0, disponibile(obs))
    return round(max(sociale_minimo(obs), min(extra, 0.2 * budget)), 2)


# ------------------------------------------------------------------ decisione

def budget_offerte(obs, a, par, membri, listino, soc, perm_costo, ctx: dict | None = None) -> float:
    """Budget per bonus (e campagne) del turno. Con USA_CRISI lo calcola cassa.budget_offerte (budget a impegni)."""
    if _cfg(ctx).USA_CRISI:
        from cer import cassa
        return cassa.budget_offerte(obs, a, par, membri, listino, soc, perm_costo, ctx)
    budget = max(0.0, disponibile(obs) - soc - perm_costo - costo_listino(listino, membri))
    return min(budget * QUOTA_BUDGET_OFFERTE * (0.6 + 0.8 * par["aggressivita"]), budget)


def decide(obs: dict, par: dict | None = None, ctx: dict | None = None) -> dict:
    """Decisione del turno. ctx (contesto.prepara) porta config, storia, registro, fase, meteo, previsione e
    semaforo di cassa; con ctx=None, o interruttori spenti, il comportamento è quello del tag manche-1."""
    par = parametri(par)
    cfg = _cfg(ctx)
    ctx = ctx if isinstance(ctx, dict) else {"cfg": SPENTO}
    sole = _memoria.setdefault("sole", {})
    tick = int(numero(obs.get("tick")))
    a = analisi.analizza(obs, sole.get(tick - 1), ctx)
    sole[tick] = analisi.somma_solare(obs)
    _memoria["ultimo_obs"] = obs
    _memoria["ultimo_ctx"] = ctx
    membri = _membri_attesi(a, obs, ctx)

    listino, info = costruisci_listino(a, obs, membri, par, ctx)
    perm = par["permanenza_eur_mese"]
    perm_costo = perm * a.giorni / 30.4 * len(a.membri)
    if cfg.USA_APERTURA:
        from cer.listino import prezzi
        prezzi.obiettivo(listino, a, obs, membri, par, ctx, info)
        # stabilità (−15%/+30% per voce) PRIMA dei tetti: i tetti di spesa, la regola del 55% e il semaforo
        # vincono sempre sul pavimento di tenuta e sul limite di calo (misurato col libro di cassa: con il limite
        # dopo i tetti l'immissione estiva restava alta e la cassa chiudeva la manche 1 a −146.000 €)
        prezzi.limita_variazione(listino, obs, ctx, info)
    else:
        _ammorbidisci(listino, obs, obs.get("limits"), ctx)
    applica_tetti(listino, a, obs, membri, par, perm_costo, info, ctx)
    if cfg.USA_CRISI:
        from cer import cassa
        cassa.tetto_premi(listino, a, obs, membri, par, ctx, info)

    if cfg.USA_SOCIALE:
        from cer import cassa
        soc = cassa.sociale(obs, a, par, ctx)
    else:
        soc = sociale(obs, a, par, ctx)
    budget = budget_offerte(obs, a, par, membri, listino, soc, perm_costo, ctx)
    if cfg.USA_FURTO:
        from cer.offerte import furto as offerte_m2
        offerte, info_off = offerte_m2.scegli(a, obs, membri, listino, par, budget, ctx)
    else:
        offerte, info_off = scegli_offerte(a, obs, membri, listino, par, budget, info["fase2"], ctx)
    campagne = []
    if cfg.USA_CAMPAGNE:
        from cer.offerte import campagne as campagne_m2
        spesa_offerte = sum(o["bonus_eur"] for o in offerte)
        campagne = campagne_m2.decidi(obs, ctx, max(0.0, budget - spesa_offerte))

    info.update({"tariffa": round(a.tariffa, 3), "m_imm": [round(x, 2) for x in a.m_imm],
                 "m_pre": [round(x, 2) for x in a.m_pre], "offerte": info_off,
                 "costo_listino": round(costo_listino(listino, membri), 2), "budget_offerte": round(budget, 2),
                 "parametri": par})
    if not cfg.tutto_spento:
        info["manche2"] = {k: ctx.get(k) for k in ("fase", "semaforo", "meteo", "segnali", "anomalie", "errori")
                           if ctx.get(k) is not None}
    _memoria["info"] = info
    return {
        "listino": listino,
        "permanenza": {"non_impresa_eur_mese": perm, "impresa_eur_mese": perm},
        "offerte": offerte,
        "campagne": campagne,
        "sociale_eur": soc,
    }


def applica_proposta(base: dict, p: dict) -> dict:
    """La proposta di Gemini contiene solo parametri: si ricalcola la decisione in codice con quelli.
    Se manca l'osservazione o qualcosa va storto si tiene la decisione di base."""
    obs = _memoria.get("ultimo_obs")
    if not isinstance(obs, dict) or not isinstance(p, dict):
        return copy.deepcopy(base)
    try:
        return decide(obs, p, _memoria.get("ultimo_ctx"))
    except Exception:  # noqa: BLE001
        return copy.deepcopy(base)
