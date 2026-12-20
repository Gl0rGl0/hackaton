"""Strategia della manche finale, passo 0 (piano-manche-finale.md, sezioni 5-8 e 13).

È la manche 1 (politica MANCHE_1) con gli errori noti corretti:
- marginali del listino mediati sugli ultimi tre turni e, dall'apertura del mercato, premio minimo sul prelievo
  8-16 anche dopo un turno di maltempo (MPRE_MIN_GIORNO);
- tetti di spesa sulla cassa vera sopra il pavimento per data (il fido all'apertura), non sulla formula con il
  debito contato due volte; premi mai oltre QUOTA_PREMI_MAX dell'incentivo atteso;
- sociale al 12% puntuale, minimo legale mentre la cassa è sotto zero o c'è il freno, rabbocco all'ultimo turno;
- budget delle offerte dai due conti di cassa di cassa/fido.py (atteso sopra il pavimento, peggiore sopra −5.500 €);
- offerte: veto sotto SOGLIA_VETO volte il listino d'origine, accettazione dalla tabella misurata
  (furto.accettazione), bonus a livelli (industrie 300 €, altre aziende 150 €, famiglie 20 € che si pagano da sole),
  mai oltre metà del margine in avanti; il fido paga solo i bonus delle aziende.
Nessun testo libero (nota, avvisi, motivo) viene letto qui. Ogni politica, se fallisce, ricade su quella della
manche 1 o su "nessuna spesa": il turno non si perde mai.
"""
from __future__ import annotations

import dataclasses
import logging
from datetime import date

from cer import config
from cer.cassa import fido
from cer.cassa.comune import cassa_eur, ultimo_turno
from cer.cassa.previsione import previsione
from cer.comuni import FASCE, _d, _l, data, limite, numero
from cer.listino import base as listino_base
from cer.mercato import (FRAZIONE_IMMESSA, GESTIONE_PER_MEMBRO, PR_FOTOVOLTAICO, PROFILO_CONSUMO, candidati_puliti,
                         costo_listino, listini_concorrenti, profili_tipo, solare_fasce, valore_listino)
from cer.offerte import furto, ottimizza
from cer.offerte import base as offerte_base
from cer.osservazione.analisi import PRODUTTORI
from cer.sociale.minimo import sociale_minimo

log = logging.getLogger("finale")

GIORNO = (2, 3)            # fasce 8-12 e 12-16
TURNI_MEDIA = 3            # media dei marginali sugli ultimi tre turni
ORIZZONTE_FINALE = 12      # turni di margine contati per un nuovo membro (manche 1: 6)
PRUDENZA_COSTO = 0.2       # costo atteso di un bonus: bonus × min(1, p + 0,2)
BONUS_SU_MARGINE_MAX = 0.5
INDUSTRIA = "piccola_industria"
RISERVA_RIENTRO_MIN = 500.0
RISERVA_RIENTRO_ACCONTO = 0.2
TOLLERANZA_DURA = 1500.0   # oltre il pavimento di tanto si taglia anche il prelievo di giorno delle imprese
QUOTA_PAREGGIO = 0.85      # il pareggio spende fino all'85% dell'incentivo atteso (M2: 71-75% dei casi pari al rivale contro 54-63% con 0,75)

# Piani del turno (piano, sezione 10): tutti rispettano pavimento, freno e rientro; cambia solo come si divide
# la spesa. Senza LLM gioca "equilibrio" (i valori sopra, verificati sui replay). Lo stratega ne sceglie uno.
PIANI = {
    "equilibrio": {"budget": 1.0, "pareggio": QUOTA_PAREGGIO, "bonus_margine": BONUS_SU_MARGINE_MAX},
    "difesa": {"budget": 0.75, "pareggio": 0.95, "bonus_margine": BONUS_SU_MARGINE_MAX},    # più listino, offerte poco sotto
    "presa": {"budget": 1.0, "pareggio": 0.75, "bonus_margine": 0.8},                     # più bonus, listino più magro
    "prudente": {"budget": 0.4, "pareggio": 0.70, "bonus_margine": 0.3},                  # cassa prima di tutto
}
PIANO_BASE = "equilibrio"
RABBOCCO_MARGINE_EUR = 5000.0   # all'ultimo turno il sociale oltre il 12% prende solo la cassa sopra questa soglia
SPAZIO_APERTURA_KWH = 1e6   # nei primi turni lo spazio di gennaio non limita i consumatori di giorno
# Vincoli dell'utente (20/12): in apertura aggressivi come in manche 1, poi produttori e consumatori insieme.
# Lo stratega non può tradirli: il codice li applica a ogni decisione, qualunque piano arrivi.
PIANI_APERTURA = ("equilibrio", "presa")             # fino a FRENO_DOPO (fido in uso): mai offerte ridotte
PIANI_DOPO = ("equilibrio", "presa", "difesa")        # prudente solo con rischio di cassa vero
RISCHIO_MARGINE_EUR = 1000.0                          # cassa prevista ai saldi a meno di 1.000 € dal pavimento


def rischio_cassa(obs, ctx) -> bool:
    """Freno attivo, cassa di oggi o cassa base prevista ai prossimi saldi (ultimo calcolo) vicina al pavimento."""
    try:
        if fido.freno(obs, ctx):
            return True
        oggi = data(_d(obs).get("tick_start"))
        if cassa_eur(obs) - fido.pavimento(ctx, oggi) < RISCHIO_MARGINE_EUR:
            return True
        m = _memoria(ctx).get("margine_saldi") or {}
        tick = int(numero(_d(obs).get("tick")))
        ultimi = [m[t] for t in sorted(m) if t <= tick][-1:]
        return bool(ultimi and ultimi[0] < RISCHIO_MARGINE_EUR)
    except Exception:  # noqa: BLE001
        log.exception("finale: rischio di cassa non calcolato")
        return False


def piani_ammessi(obs, ctx) -> tuple[str, ...]:
    oggi = data(_d(obs).get("tick_start"))
    if not fido.dopo_freno(ctx, oggi):
        return PIANI_APERTURA
    return PIANI_DOPO + (("prudente",) if rischio_cassa(obs, ctx) else ())


def vincola_piano(par: dict, obs, ctx) -> dict:
    """Riporta a "equilibrio" un piano non ammesso in questo turno (anche se riusato da un turno prima)."""
    nome = par.get("piano")
    if nome in piani_ammessi(obs, ctx):
        return par
    if nome not in (None, PIANO_BASE):
        log.info("finale: piano %s non ammesso al turno %s, gioco %s", nome, _d(obs).get("tick"), PIANO_BASE)
    return {**par, "piano": PIANO_BASE}


def piano(par) -> dict:
    nome = _d(par).get("piano")
    return PIANI.get(nome if isinstance(nome, str) else "", PIANI[PIANO_BASE])


def stato(ctx) -> dict:
    """ctx["finale"]: quello che le politiche si passano nel turno (budget, freno, premi al giorno)."""
    if not isinstance(ctx, dict):
        return {}
    s = ctx.get("finale")
    if not isinstance(s, dict):
        s = ctx["finale"] = {}
    return s


def _memoria(ctx) -> dict:
    st = _d(ctx).get("stato")
    if not isinstance(st, dict):
        return {}
    m = st.get("finale")
    if not isinstance(m, dict):
        m = st["finale"] = {"marginali": {}}
    return m


def aperto(ctx) -> bool:
    return bool(_d(_d(ctx).get("apertura")).get("aperto"))


# ------------------------------------------------------------------ marginali del listino

def marginali(a, obs: dict, ctx: dict | None):
    """Copia di `a` con m_imm e m_pre mediati sugli ultimi TURNI_MEDIA turni (togliendo l'oscillazione del meteo di
    un solo turno) e, dall'apertura, m_pre di 8-16 almeno MPRE_MIN_GIORNO. Se qualcosa va storto, `a` com'è."""
    try:
        cfg = config.da_contesto(ctx)
        mem = _memoria(ctx).setdefault("marginali", {}) if isinstance(ctx, dict) else {}
        tick = int(numero(obs.get("tick")))
        if a.ore_osservate > 0:
            mem[tick] = (list(a.m_imm), list(a.m_pre))
        storico = [mem[t] for t in sorted(mem) if t <= tick][-TURNI_MEDIA:]
        if storico:
            m_imm = [sum(s[0][f] for s in storico) / len(storico) for f in range(FASCE)]
            m_pre = [sum(s[1][f] for s in storico) / len(storico) for f in range(FASCE)]
        else:
            m_imm, m_pre = list(a.m_imm), list(a.m_pre)
        if aperto(ctx):
            for f in GIORNO:
                m_pre[f] = max(m_pre[f], cfg.MPRE_MIN_GIORNO)
        return dataclasses.replace(a, m_imm=m_imm, m_pre=m_pre)
    except Exception:  # noqa: BLE001
        log.exception("finale: marginali falliti")
        return a


# ------------------------------------------------------------------ listino

def listino_finale(listino, a, obs, membri, par, ctx, info) -> None:
    """Calo massimo 25% per voce a turno, nessun limite agli aumenti (come la manche 1)."""
    listino_base.ammorbidisci(listino, obs)


def tetti_finale(listino, a, obs, membri, par, perm_costo, info, ctx) -> None:
    """Tetti della manche 1 con la cassa vera sopra il pavimento per data al posto del disponibile col debito
    doppio; con il freno la quota scende al 55% dell'incentivo atteso e niente cassa oltre l'entrata."""
    cfg = config.da_contesto(ctx)
    oggi = data(obs.get("tick_start"))
    frenato = fido.freno(obs, ctx)
    disp = 0.0 if frenato else max(0.0, cassa_eur(obs) - fido.pavimento(ctx, oggi))
    quota = 0.55 if frenato else cfg.QUOTA_PREMI_MAX
    listino_base.applica_tetti(listino, a, obs, membri, par, perm_costo, info, ctx, disp=disp, quota_max=quota,
                              imprese_anno=True)
    if not frenato:  # pareggio mirato del miglior rivale sui segmenti che rendono, entro la spesa ammessa
        from cer.listino import pareggio
        entrata = numero(info.get("entrata_attesa"))
        # premi entro QUOTA_PAREGGIO dell'incentivo atteso; d'inverno (pavimento sotto zero) anche un po' di cassa
        inverno = fido.pavimento(ctx, oggi) <= -2000
        spesa = max(costo_listino(listino, membri), piano(par)["pareggio"] * entrata + (0.15 * disp if inverno else 0.0))
        perm = {"non_impresa": par["permanenza_eur_mese"],
                "impresa": par.get("permanenza_imprese_eur_mese", par["permanenza_eur_mese"])}
        pareggio.pareggia(listino, a, obs, membri, perm, spesa, info)
    rientro(listino, a, obs, membri, ctx, info)
    s = stato(ctx)
    s["freno"] = frenato
    s["premi_giorno"] = costo_listino(listino, membri) / max(a.giorni, 1.0)
    info["freno"] = frenato


def _leve_rientro(a) -> list[tuple[str, str, tuple[int, ...], float]]:
    """Ordine dei tagli (piano, sezione 6): immissione nelle ore sature, poi il resto dell'immissione fino a metà,
    poi il prelievo dei privati, poi il prelievo delle imprese fino a metà, infine tutto."""
    sature = tuple(f for f in range(FASCE) if a.m_imm[f] < 0.5)
    altre = tuple(f for f in range(FASCE) if f not in sature)
    tutte = tuple(range(FASCE))
    return [("*", "immissione", sature, 1.0), ("*", "immissione", altre, 0.5),
            ("non_impresa", "prelievo", tutte, 0.5), ("impresa", "prelievo", tutte, 0.5),
            ("*", "immissione", tutte, 1.0), ("*", "prelievo", tutte, 1.0)]


def _costo_leva(listino, membri, cat, canale, fasce) -> float:
    chiave = "imm" if canale == "immissione" else "pre"
    return sum(listino[m["cat"]][canale][f] * m[chiave][f] for m in membri
               if cat == "*" or m["cat"] == cat for f in fasce)


def _taglia(listino, membri, leve, togli: float, tagli: list) -> float:
    for cat, canale, fasce, massimo in leve:
        if togli <= 1e-6 or not fasce:
            continue
        c = _costo_leva(listino, membri, cat, canale, fasce)
        if c <= 1e-6:
            continue
        f = max(1.0 - massimo, 1.0 - togli / c)
        for k in listino:
            if cat in ("*", k):
                listino[k][canale] = [round(v * f, 4) if i in fasce else v for i, v in enumerate(listino[k][canale])]
        togli -= (1.0 - f) * c
        tagli.append((cat, canale, len(fasce), round(f, 3)))
    return togli


def _scarto(listino, a, obs, membri, ctx, riserva_su: bool) -> tuple[float, float]:
    """(euro di listino del turno da togliere, costo attuale) perché i prossimi tre saldi base restino sopra il
    pavimento per data (più una riserva per l'errore di previsione se riserva_su, meno TOLLERANZA_DURA se no)."""
    costo = costo_listino(listino, membri)
    if costo <= 1e-6:
        return 0.0, costo
    prev = previsione(obs, ctx, costo / max(a.giorni, 1.0), None, 0.0)
    saldi = [x for x in (_d(prev).get("saldi") or []) if isinstance(x, dict)]
    peggio, idx = 0.0, -1
    for i, x in enumerate(saldi):
        if riserva_su:  # margine per l'errore della previsione (misurato fino a 1.500 € a saldo sulla manche 1)
            extra = max(RISERVA_RIENTRO_MIN, RISERVA_RIENTRO_ACCONTO * numero(x.get("acconto")))
        else:
            extra = -TOLLERANZA_DURA
        m = numero(x.get("base"), -1e9, 1e9) - fido.pavimento(ctx, data(x.get("data"))) - extra
        if m < peggio:
            peggio, idx = m, i
    if idx < 0:
        return 0.0, costo
    premi = sum(numero(x.get("premi")) for x in saldi[:idx + 1])
    if premi <= 1e-6:
        return 0.0, costo
    return min(1.0, 1.1 * -peggio / premi) * costo, costo


def rientro(listino, a, obs, membri, ctx, info, giri: int = 3) -> None:
    """Il listino resta dentro la cassa prevista (scenario base, con il sole stagionale che cala in autunno: la
    prova di cer_05 è finita a −8.980 € per il crollo dell'acconto di novembre). Due livelli:
    - pavimento per data più una riserva: si taglia l'immissione nelle ore sature, poi metà del resto
      dell'immissione, metà del prelievo dei privati e metà di quello delle imprese;
    - solo se la previsione va oltre il pavimento di TOLLERANZA_DURA si taglia tutto il resto.
    Così il premio sul prelievo di giorno delle imprese (che tiene i membri: manche 2) resta almeno a metà."""
    try:
        tagli: list = []
        leve = _leve_rientro(a)
        togli, _c = _scarto(listino, a, obs, membri, ctx, True)   # una volta sola: i tagli a metà non si sommano
        if togli > 1e-6:
            _taglia(listino, membri, leve[:4], togli, tagli)
        for _ in range(giri):
            togli, _c = _scarto(listino, a, obs, membri, ctx, False)
            if togli <= 1e-6:
                break
            _taglia(listino, membri, leve, togli, tagli)
        if tagli:
            info["rientro"] = tagli[:12]
    except Exception:  # noqa: BLE001
        log.exception("finale: rientro fallito")


def nessun_tetto(listino, a, obs, membri, par, ctx, info) -> None:
    """Niente tetto sull'acconto (era il freno della manche 2)."""


# ------------------------------------------------------------------ sociale

def sociale_finale(obs, a, par, ctx) -> float:
    """12% puntuale dell'incentivo maturato (QUOTA_SOCIALE_BASE), minimo legale con la cassa sotto zero o col
    freno; all'ultimo turno si versa la cassa oltre RABBOCCO_MARGINE_EUR (5.000 €), purché la cassa prevista dopo il
    saldo di dicembre resti sopra zero (regola dell'utente del 19/12)."""
    minimo = sociale_minimo(obs)
    try:
        cfg = config.da_contesto(ctx)
        ytd = _d(_d(obs.get("cer")).get("year_to_date"))
        c0 = cassa_eur(obs)
        if c0 < 0 or fido.freno(obs, ctx):
            return round(minimo, 2)
        puntuale = max(0.0, cfg.QUOTA_SOCIALE_BASE * numero(ytd.get("incentivo_maturato")) - numero(ytd.get("sociale")))
        soc = max(minimo, min(puntuale, minimo + max(0.0, c0 - cfg.RISERVA_SOCIALE_EUR)))
        if ultimo_turno(obs, ctx):
            # rabbocco solo se in cassa resta molto (scelta dell'utente del 20/12: sociale fisso al 12% nell'anno)
            soc = max(soc, minimo + max(0.0, c0 - max(cfg.SOCIALE_ULTIMO_MARGINE_EUR, RABBOCCO_MARGINE_EUR)))
            prev = previsione(obs, ctx, stato(ctx).get("premi_giorno"), soc, 0.0)
            dopo = _d(prev).get("dopo_ultimo_saldo_base")
            if isinstance(dopo, (int, float)) and dopo < 0:
                soc = max(minimo, soc + dopo)
        return round(max(minimo, soc), 2)
    except Exception:  # noqa: BLE001
        log.exception("finale: sociale fallito")
        return round(minimo, 2)


# ------------------------------------------------------------------ budget e offerte

def budget_finale(obs, a, par, membri, listino, soc, perm_costo, ctx) -> float:
    """Costo atteso dei bonus che la cassa regge (scenario atteso sopra il pavimento). Il tetto nominale dello
    scenario peggiore va in ctx["finale"]["budget_peggiore"] (lo usano le offerte e la validazione)."""
    s = stato(ctx)
    premi_giorno = costo_listino(listino, membri) / max(a.giorni, 1.0)
    m = fido.margini(obs, ctx, premi_giorno, soc)
    f = piano(par)["budget"]   # un piano può solo spendere meno di quanto regge la cassa
    try:   # margine della cassa base prevista sul pavimento, per rischio_cassa del turno dopo
        marg = [numero(_d(x).get("base"), -1e9, 1e9) - fido.pavimento(ctx, data(_d(x).get("data")))
                for x in _l(m.get("saldi"))]
        if marg and isinstance(_d(ctx).get("stato"), dict):
            _memoria(ctx).setdefault("margine_saldi", {})[int(numero(obs.get("tick")))] = round(min(marg), 2)
    except Exception:  # noqa: BLE001
        log.exception("finale: margine dei saldi non salvato")
    s.update({"budget_atteso": m["atteso"] * f, "budget_peggiore": m["peggiore"] * f, "freno": m["freno"],
              "saldi": m["saldi"], "sociale": soc})
    return m["atteso"] * f


def _bonus_livello(tipo: str, bonus_max: float, cfg: config.Config) -> float:
    if tipo.startswith("famiglia"):
        return min(bonus_max, cfg.BONUS_FAMIGLIA_EUR)
    if tipo == INDUSTRIA:
        return min(bonus_max, cfg.BONUS_INDUSTRIA_EUR)
    return min(bonus_max, cfg.BONUS_AZIENDA_EUR)


def offerte_finale(a, obs, membri, listino, par, budget, info_listino, ctx):
    """Offerte del passo 0: valore come in manche 1 (energia condivisa attesa entro lo spazio libero per fascia),
    veto e accettazione misurati, bonus a livelli, due conti di cassa."""
    cfg = config.da_contesto(ctx)
    s = stato(ctx)
    quota_ing = cfg.QUOTA_INGRESSO_EUR
    frenato = bool(s.get("freno"))
    peggiore = numero(s.get("budget_peggiore"))
    inizio = data(obs.get("tick_start")) or date.min
    solare = solare_fasce(obs)
    if sum(solare) <= 0:
        solare = [x * a.giorni for x in a.kwh_per_kwp_f]
    profili = profili_tipo(a, membri)
    nostro_id = _d(obs.get("cer")).get("id")
    conc = {i: (l, pc) for i, l, pc in listini_concorrenti(obs, nostro_id)}
    fiducie = {_d(x).get("id"): numero(_d(x).get("fiducia"), 0, 1, 0.5)
               for x in (_d(obs.get("market")).get("cers") or []) if isinstance(x, dict)}
    orizzonte = max(min(a.turni_rimasti - 1, ORIZZONTE_FINALE), 0)
    bonus_max = numero(limite(obs, "bonus_max_eur", 0.0))
    max_n = int(numero(limite(obs, "max_offerte", 0)))
    mesi = a.giorni / 30.4
    perm_noi = {"non_impresa": par["permanenza_eur_mese"],
                "impresa": par.get("permanenza_imprese_eur_mese", par["permanenza_eur_mese"])}
    gia = {m["id"] for m in a.membri}
    peso_cons = 1.0 if info_listino.get("fase2") else par["peso_consumatori"]
    # campana: valore in avanti di ogni candidato fino a fine partita (se manca, valore della manche 1)
    camp, base_c = None, 0.0
    try:
        from cer import campana
        camp = campana.da_analisi(a, obs, ctx)
        base_c = camp.valore() if camp is not None else 0.0
    except Exception:  # noqa: BLE001
        log.exception("finale: campana non disponibile, valore della manche 1")
        camp = None
    turni_dopo = max(a.turni_rimasti - 1, 0)
    valore_kwh = a.tariffa * (1 + par["peso_incentivo"])

    # primi turni (mercato non ancora aperto, fido in uso): i consumatori di giorno si prendono adesso che costano
    # poco anche se a gennaio il loro prelievo non è ancora condiviso; valgono da aprile (campana, sezione 2)
    m_pre_off, spazio_pre = list(a.m_pre), list(a.spazio_pre_f)
    in_apertura = not fido.dopo_freno(ctx, inizio if inizio != date.min else None)
    if not aperto(ctx) and in_apertura:
        for f in GIORNO:
            m_pre_off[f] = max(m_pre_off[f], cfg.MPRE_MIN_GIORNO)
            spazio_pre[f] = max(spazio_pre[f], SPAZIO_APERTURA_KWH)

    voci, dettagli, uso, voci_c = [], {}, {}, {}
    scartati = {"bloccati": 0, "veto": 0, "senza_valore": 0}
    for c in candidati_puliti(obs):
        if c["id"] in gia:
            continue
        libero = data(c["libero_dal"])
        if libero and libero > inizio:
            scartati["bloccati"] += 1
            continue
        tipo, cat = c["tipo"], c["categoria"]
        produttore = tipo in PRODUTTORI and c["kwp"] > 0
        imm = [0.0] * FASCE
        if produttore:
            kwp = c["kwp"] * offerte_base.SCONTO_DICHIARAZIONI
            fr = FRAZIONE_IMMESSA.get(tipo, 0.6)
            imm = [kwp * solare[f] * PR_FOTOVOLTAICO * fr for f in range(FASCE)]
        consumo = c["consumo_kwh"] * offerte_base.SCONTO_DICHIARAZIONI * a.giorni / 365
        forma = profili.get(tipo, PROFILO_CONSUMO)
        pre = [consumo * forma[f] * (0.6 if produttore else 1.0) for f in range(FASCE)]
        sh_imm = [min(imm[f] * a.m_imm[f], a.spazio_imm_f[f]) for f in range(FASCE)]
        sh_pre = [min(pre[f] * m_pre_off[f], spazio_pre[f]) for f in range(FASCE)]
        condivisa = sum(sh_imm) + sum(sh_pre)
        premio = valore_listino(listino, cat, imm, pre)
        v_noi = premio + perm_noi[cat] * mesi
        margine = a.tariffa * (1 + par["peso_incentivo"]) * condivisa - premio - GESTIONE_PER_MEMBRO
        margine_tot, kwh_avanti, di, dp = margine * orizzonte, condivisa * orizzonte, None, None
        if camp is not None:
            di, dp = campana.orario(imm, a.giorni), campana.orario(pre, a.giorni)
            kwh_avanti = camp.delta(di, dp, base_c)
            margine_tot = valore_kwh * kwh_avanti - (premio + GESTIONE_PER_MEMBRO) * turni_dopo
            condivisa = kwh_avanti / max(turni_dopo, 1)
        # in apertura le famiglie (offerta pagata dalla quota d'ingresso) bastano a margine positivo
        soglia = 0.0 if (in_apertura and tipo.startswith("famiglia")) else 25.0
        if margine_tot <= soglia or kwh_avanti < 1:
            scartati["senza_valore"] += 1
            continue
        # prima il listino, poi il bonus: chi sta in una CER che gli vale più di noi / 1,2 non riceve offerte
        origine = c["cer_attuale"] if c["cer_attuale"] and c["cer_attuale"] != nostro_id else None
        rapporto, rapporto_migliore = 10.0, None
        if origine is not None:
            lo = conc.get(origine)
            v_lui = (valore_listino(lo[0], cat, imm, pre) + lo[1][cat] * mesi) if lo else 0.0
            rapporto = v_noi / v_lui if v_lui > 1e-6 else 10.0
            if rapporto < cfg.SOGLIA_VETO:
                scartati["veto"] += 1
                continue
        else:
            v_best = max((valore_listino(l, cat, imm, pre) + pc[cat] * mesi for l, pc in conc.values()), default=0.0)
            rapporto_migliore = v_noi / v_best if v_best > 1e-6 else None
        bonus = _bonus_livello(tipo, bonus_max, cfg)
        if not tipo.startswith("famiglia"):
            bonus = min(bonus, max(quota_ing, piano(par)["bonus_margine"] * margine_tot))
        if frenato:
            bonus = min(bonus, quota_ing)
        bonus = round(bonus, 2)
        if bonus <= 0:
            continue
        p = furto.accettazione(tipo, origine is None, bonus, rapporto, cfg.SOGLIA_VETO,
                               fiducie.get(origine) if origine else None, False, rapporto_migliore)
        if p <= 0:
            scartati["veto"] += 1
            continue
        peso = 1.0 if (produttore or camp is not None) else peso_cons
        valore = p * kwh_avanti * peso
        gratis = bonus <= quota_ing            # si paga con la quota d'ingresso
        costo = 0.01 if gratis else bonus * min(1.0, p + PRUDENZA_COSTO)
        voci.append((c["id"], valore, costo))
        uso[c["id"]] = [p * x for x in sh_imm + sh_pre]
        if di is not None:
            voci_c[c["id"]] = {"di": di, "dp": dp, "p": p, "costo": costo, "peso": peso}
        dettagli[c["id"]] = {"bonus": bonus, "tipo": tipo, "kwh": round(condivisa), "p": round(p, 2),
                             "gratis": gratis, "valore": round(valore, 1),
                             "rapporto": round(rapporto, 3) if origine else None}

    cap_budget = budget + 0.01 * len(voci)     # le offerte gratis non consumano budget
    scelti, metodo = None, ""
    if camp is not None and voci_c:
        try:
            scelti, metodo = campana.scegli_greedy(camp, voci_c, cap_budget, max_n), "campana"
        except Exception:  # noqa: BLE001
            log.exception("finale: greedy sulla campana fallito, zaino della manche 1")
            scelti = None
    if scelti is None:
        scelti, metodo = ottimizza.zaino(voci, cap_budget, max_n, uso, a.spazio_imm_f + spazio_pre)
    # scenario peggiore: se accettano tutti, i bonus nominali (non gratis) restano entro il margine peggiore
    scelti.sort(key=lambda cid: -dettagli[cid]["valore"])
    tenuti, nominale = [], 0.0
    for cid in scelti:
        dt = dettagli[cid]
        if not dt["gratis"]:
            if nominale + dt["bonus"] > peggiore:
                continue
            nominale += dt["bonus"]
        tenuti.append(cid)
    offerte = [{"candidate_id": cid, "bonus_eur": dettagli[cid]["bonus"]} for cid in tenuti]
    attese = sum(dettagli[cid]["p"] for cid in tenuti)
    mem = _memoria(ctx)
    if mem is not None and isinstance(ctx, dict) and isinstance(ctx.get("stato"), dict):
        # per lo stratega: offerte attese contro accettate al turno dopo (last_tick.offerte)
        mem.setdefault("offerte_attese", {})[int(numero(obs.get("tick")))] = {"n": len(tenuti), "attese": round(attese, 1)}
    deficit = None
    if camp is not None:
        try:
            deficit = camp.deficit()
        except Exception:  # noqa: BLE001
            deficit = None
    return offerte, {"attese": round(attese, 1), "deficit_campana_kwh": deficit,
                     "kwh_avanti_attesi": round(sum(dettagli[cid]["valore"] for cid in tenuti)), "metodo": metodo, "valutati": len(voci), "scartati": scartati,
                     "budget_atteso": round(budget, 2), "budget_peggiore": round(peggiore, 2),
                     "bonus_nominali": round(nominale, 2),
                     "scelti": [dict(id=cid, **dettagli[cid]) for cid in tenuti]}


def nessuna_campagna(obs, ctx, budget, offerte) -> list:
    return []
