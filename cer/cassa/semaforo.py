"""Semaforo di cassa (verde, giallo, arancione, rosso con isteresi), spendibile del turno e budget a impegni
per offerte e campagne. Usati con USA_CRISI (e da sociale puntuale e furto).

Il semaforo guarda il margine sul pavimento della cassa prevista nello scenario prudente ai due prossimi saldi
(cer/cassa/previsione.py): verde se il margine copre la riserva, giallo se è positivo, arancione se è negativo,
rosso se la cassa è già a fondo fido o se l'arancione dura senza migliorare. Lo stato del semaforo da un turno
all'altro sta nella memoria di cassa (ctx["stato"]["cassa"]["sem"]).
"""
from __future__ import annotations

import logging

from cer import config, mercato
from cer.cassa.comune import cassa_eur, fido_eur, pavimento, stato, ultimo_turno
from cer.cassa.previsione import RATE_BONUS, SALDI_PREVISTI, previsione
from cer.comuni import come_dict, come_lista, data, numero
from cer.sociale.minimo import sociale_minimo

log = logging.getLogger("cassa")
LIVELLI = ("verde", "giallo", "arancione", "rosso")
# posizione di ogni livello in LIVELLI: il semaforo ragiona su questi numeri (più alto = peggio)
VERDE, GIALLO, ARANCIONE, ROSSO = range(len(LIVELLI))

SALDI_GUARDATI = 2                  # il semaforo e lo spendibile guardano i due prossimi saldi
QUOTA_FIDO_MINIMA_ROSSO = 0.8       # rosso se la cassa prudente minima scende sotto questa quota del fido
TURNI_BUONI_PER_MIGLIORARE = 2      # isteresi: il livello migliora solo dopo due turni buoni di fila
TURNI_ARANCIONI_PER_ROSSO = 3       # tre turni arancioni di fila senza miglioramento diventano rosso
MIGLIORAMENTO_MIN_EUR = 1.0         # di quanto deve salire il margine perché l'arancione "migliori"
CONTATORE_MAX = 100                 # tetto largo ai contatori dell'isteresi letti dalla memoria
MAX_OFFERTE_LETTE = 1000            # tetto largo al limite max_offerte
OFFERTE_CONTATE_IN_CRISI = 10       # con arancione e rosso il budget copre al più dieci offerte
BONUS_MAX_LETTO_EUR = 1e5           # tetto largo al limite bonus_max_eur
PAVIMENTO_MIN_EUR = -1e7            # tetto largo (verso il basso) al pavimento letto dal semaforo
CASSA_PREVISTA_MAX_EUR = 1e9        # tetto largo alla cassa prevista dopo l'ultimo saldo
GIORNI_TURNO_MAX = 400.0            # tetto largo ai giorni del turno letti dall'analisi


def _dict_non_vuoto(ctx: dict, chiave: str) -> dict | None:
    """ctx[chiave] se è un dict con qualcosa dentro (previsione o semaforo già calcolati), altrimenti None."""
    valore = ctx.get(chiave)
    return valore if isinstance(valore, dict) and valore else None


def _riserva(previsione_cassa: dict, obs, ctx) -> float:
    """Riserva di cassa (€): una quota dell'acconto del mese per il maltempo, mai sotto RISERVA_MIN_EUR;
    all'ultimo turno non oltre il margine che si tiene comunque sopra zero."""
    cfg = config.da_contesto(ctx)
    riserva = max(cfg.RISERVA_MIN_EUR, cfg.RISERVA_METEO * numero(come_dict(previsione_cassa).get("acconto_mese")))
    if ultimo_turno(obs, ctx):
        riserva = min(riserva, cfg.SOCIALE_ULTIMO_MARGINE_EUR)
    return riserva


def _margini(previsione_cassa: dict, quanti_saldi: int = SALDI_GUARDATI) -> list[float]:
    """Margine sul pavimento della cassa prudente a ciascuno dei prossimi saldi (€)."""
    saldi = come_lista(come_dict(previsione_cassa).get("saldi"))[:quanti_saldi]
    return [saldo["prudente"] - saldo["pavimento"] for saldo in saldi]


def semaforo(obs: dict, ctx: dict) -> dict:
    """{"livello": "verde"|"giallo"|"arancione"|"rosso", "pavimento": eur, "riserva": eur,
        "tetto_premi": eur premi del mese ammessi o None, "budget_impegni": eur per bonus/campagne,
        "sociale_ammesso": "pieno"|"base"|"minimo", "spendibile": eur}
    Non solleva mai: se qualcosa si rompe ritorna un giallo senza spesa."""
    try:
        return _semaforo(obs if isinstance(obs, dict) else {}, ctx if isinstance(ctx, dict) else {})
    except Exception:  # noqa: BLE001
        log.exception("cassa: semaforo fallito")
        return {"livello": "giallo", "pavimento": 0.0, "riserva": config.da_contesto(ctx).RISERVA_MIN_EUR,
                "tetto_premi": None, "budget_impegni": 0.0, "sociale_ammesso": "minimo", "spendibile": 0.0}


def _livello_grezzo(cfg: config.Config, margine: float, riserva: float, cassa_oggi: float,
                    minima_prudente: float, fido: float) -> int:
    """Livello del turno senza isteresi: dal margine peggiore sul pavimento, e rosso a fondo fido."""
    if margine >= riserva:
        livello = VERDE
    elif margine >= 0:
        livello = GIALLO
    else:
        livello = ARANCIONE
    if cassa_oggi < -cfg.CRISI_ROSSO_FIDO * fido or minima_prudente < -QUOTA_FIDO_MINIMA_ROSSO * fido:
        livello = ROSSO
    return livello


def _livello_con_isteresi(obs: dict, ctx: dict, grezzo: int, margine: float) -> int:
    """Applica l'isteresi al livello grezzo e salva il nuovo stato del semaforo nella memoria di cassa.
    Si peggiora subito, si migliora solo dopo due turni buoni di fila; l'arancione che non migliora per tre
    turni diventa rosso."""
    memoria = stato(ctx)
    tick = obs.get("tick")
    precedente = memoria.get("sem") if isinstance(memoria.get("sem"), dict) else {}
    if precedente.get("tick") == tick:      # ricalcolo nello stesso turno: si riparte dallo stato del turno prima
        precedente = come_dict(precedente.get("prima"))
    livello_precedente = int(numero(precedente.get("livello"), VERDE, ROSSO))
    turni_buoni = int(numero(precedente.get("buoni"), 0, CONTATORE_MAX))
    turni_arancioni = int(numero(precedente.get("arancioni"), 0, CONTATORE_MAX))
    margine_precedente = precedente.get("margine")

    if grezzo == ARANCIONE:
        migliora = (isinstance(margine_precedente, (int, float))
                    and margine > margine_precedente + MIGLIORAMENTO_MIN_EUR)
        turni_arancioni = 0 if migliora else turni_arancioni + 1
        if turni_arancioni >= TURNI_ARANCIONI_PER_ROSSO:
            grezzo = ROSSO
    else:
        turni_arancioni = 0

    if not precedente:
        livello = grezzo
    elif grezzo >= livello_precedente:
        livello, turni_buoni = grezzo, 0
    else:
        turni_buoni += 1
        if turni_buoni >= TURNI_BUONI_PER_MIGLIORARE:
            livello, turni_buoni = grezzo, 0
        else:
            livello = livello_precedente

    nuovo = {"tick": tick, "livello": livello, "buoni": turni_buoni, "arancioni": turni_arancioni,
             "margine": margine}
    nuovo["prima"] = {chiave: valore for chiave, valore in precedente.items() if chiave != "prima"}
    memoria["sem"] = nuovo
    return livello


def _tetto_premi(cfg: config.Config, obs: dict, ctx: dict, nome_livello: str, acconto_mese: float) -> float | None:
    """Premi del mese ammessi (€): una quota dell'acconto atteso, più stretta d'inverno e in presa, e quella di
    crisi col rosso. None se l'acconto atteso non è noto."""
    if nome_livello == "rosso":
        return cfg.CRISI_PREMI_ROSSO * acconto_mese
    if acconto_mese > 0:
        inizio_turno = data(obs.get("tick_start"))
        inverno = bool(inizio_turno and inizio_turno.month < 3) or ctx.get("fase") == "presa"
        return (cfg.PREMI_SU_ACCONTO_INVERNO if inverno else cfg.PREMI_SU_ACCONTO) * acconto_mese
    return None


def _sociale_ammesso(nome_livello: str, cassa_oggi: float) -> str:
    """Quanto sociale si può versare: solo il minimo in crisi o con la cassa sotto zero, pieno solo col verde."""
    if nome_livello in ("arancione", "rosso") or cassa_oggi < 0:
        return "minimo"
    return "pieno" if nome_livello == "verde" else "base"


def _semaforo(obs: dict, ctx: dict) -> dict:
    """Il semaforo vero e proprio (può sollevare: `semaforo` lo protegge). Usa la previsione già nel contesto,
    se c'è, altrimenti la calcola."""
    cfg = config.da_contesto(ctx)
    previsione_cassa = _dict_non_vuoto(ctx, "previsione")
    if previsione_cassa is None:
        previsione_cassa = previsione(obs, ctx)
    cassa_oggi = cassa_eur(obs)
    fido = fido_eur(obs, ctx)
    riserva = _riserva(previsione_cassa, obs, ctx)
    # senza saldi previsti resta il margine della cassa di oggi sul pavimento di oggi
    margini = _margini(previsione_cassa) or [cassa_oggi - pavimento(ctx, data(obs.get("tick_start")))]
    margine = min(margini)
    prudenti = [saldo["prudente"] for saldo in come_lista(previsione_cassa.get("saldi"))[:SALDI_GUARDATI]]
    minima_prudente = min([cassa_oggi] + prudenti)
    grezzo = _livello_grezzo(cfg, margine, riserva, cassa_oggi, minima_prudente, fido)

    # isteresi: si peggiora subito, si migliora solo dopo due turni buoni di fila
    livello = _livello_con_isteresi(obs, ctx, grezzo, margine)

    nome_livello = LIVELLI[livello]
    pavimento_oggi = pavimento(ctx, data(obs.get("tick_start")))
    acconto_mese = numero(previsione_cassa.get("acconto_mese"))
    esito = {"livello": nome_livello, "pavimento": pavimento_oggi, "riserva": round(riserva, 2),
             "tetto_premi": _tetto_premi(cfg, obs, ctx, nome_livello, acconto_mese),
             "sociale_ammesso": _sociale_ammesso(nome_livello, cassa_oggi), "margine": round(margine, 2),
             "minima_prudente": round(minima_prudente, 2), "acconto_mese": round(acconto_mese, 2),
             "margini": [round(margine_saldo, 2) for margine_saldo in margini]}
    esito["spendibile"] = round(_spendibile(obs, ctx, esito, previsione_cassa, rosso=True), 2)
    esito["budget_impegni"] = round(_budget_da_previsione(obs, ctx, esito, previsione_cassa), 2)
    return esito


def _rosso_ammesso(ctx, previsione_cassa) -> bool:
    """Il rosso a inizio anno solo se, nello scenario prudente, la cassa torna sopra zero all'ultimo saldo entro
    PONTE_FINO_AL. Si controlla solo quando quel saldo è fra i due prossimi (prima non lo si vede bene)."""
    saldi = come_lista(come_dict(previsione_cassa).get("saldi"))[:SALDI_PREVISTI]
    for posizione, saldo in enumerate(saldi):
        ha_un_saldo_dopo = posizione + 1 < len(saldi)
        ultimo_col_ponte = saldo["pavimento"] < 0 and ha_un_saldo_dopo and saldi[posizione + 1]["pavimento"] >= 0
        if ultimo_col_ponte and posizione < SALDI_GUARDATI:
            return saldo["prudente"] >= 0
    return True


def _spendibile(obs, ctx, semaforo_turno, previsione_cassa, rosso: bool = True) -> float:
    """Spesa discrezionale del turno (oltre il minimo legale del sociale).
    Si prende il minimo fra (a) cassa netta − pavimento − riserva minima e (b) il margine sul pavimento della
    cassa prevista nello scenario prudente ai due prossimi saldi, con il solo sociale minimo in questo turno.
    La riserva meteo (RISERVA_METEO × acconto) è già dentro lo scenario prudente (acconto ridotto): contarla
    anche qui toglierebbe tutta la cassa d'estate (misurato sulla manche 1: sociale fermo per mesi).
    Ultimo turno: cassa − SOCIALE_ULTIMO_MARGINE_EUR, e la cassa prevista dopo l'ultimo saldo resta sopra zero."""
    cfg = config.da_contesto(ctx)
    cassa_oggi = cassa_eur(obs)
    rosso_ammesso = rosso and _rosso_ammesso(ctx, previsione_cassa)
    pavimento_oggi = 0.0
    if rosso_ammesso:
        pavimento_oggi = numero(come_dict(semaforo_turno).get("pavimento"), PAVIMENTO_MIN_EUR, 0.0)
    sociale_minimo_eur = sociale_minimo(obs)
    con_sociale_minimo = previsione(obs, ctx, sociale_turno=sociale_minimo_eur)
    if ultimo_turno(obs, ctx):
        dopo_ultimo_saldo = con_sociale_minimo.get("dopo_ultimo_saldo_base")
        oltre_il_margine = cassa_oggi - sociale_minimo_eur - cfg.SOCIALE_ULTIMO_MARGINE_EUR
        if dopo_ultimo_saldo is None:
            return oltre_il_margine
        return min(oltre_il_margine, numero(dopo_ultimo_saldo, -CASSA_PREVISTA_MAX_EUR, CASSA_PREVISTA_MAX_EUR))
    cassa_libera_oggi = cassa_oggi - sociale_minimo_eur - pavimento_oggi - cfg.RISERVA_MIN_EUR
    margini_ai_saldi = [
        saldo["prudente"] - (saldo["pavimento"] if rosso_ammesso else max(0.0, saldo["pavimento"]))
        for saldo in come_lista(con_sociale_minimo.get("saldi"))[:SALDI_GUARDATI]]
    return min([cassa_libera_oggi] + margini_ai_saldi)


def spendibile(obs: dict, ctx: dict, rosso: bool = True) -> float:
    """Cassa netta − pavimento − riserva (B1), senza il doppio conteggio del debito (la cassa è già netta).
    rosso=False: pavimento zero (per sociale in più e campagne, che non usano mai il rosso).
    Non solleva mai: se qualcosa si rompe ritorna zero, o la cassa se è negativa."""
    try:
        obs = obs if isinstance(obs, dict) else {}
        ctx = ctx if isinstance(ctx, dict) else {}
        semaforo_turno = _dict_non_vuoto(ctx, "semaforo")
        previsione_cassa = _dict_non_vuoto(ctx, "previsione")
        if previsione_cassa is None:
            previsione_cassa = previsione(obs, ctx)
        if semaforo_turno is None:
            semaforo_turno = {"pavimento": pavimento(ctx, data(obs.get("tick_start"))),
                              "riserva": _riserva(previsione_cassa, obs, ctx)}
        return _spendibile(obs, ctx, semaforo_turno, previsione_cassa, rosso)
    except Exception:  # noqa: BLE001
        log.exception("cassa: spendibile fallito")
        return min(0.0, cassa_eur(obs if isinstance(obs, dict) else {}))


def _budget_da_previsione(obs, ctx, semaforo_turno, previsione_cassa) -> float:
    """Budget di bonus (in tre rate) che tiene la cassa prevista prudente sopra il pavimento a ogni saldo."""
    cfg = config.da_contesto(ctx)
    livello = come_dict(semaforo_turno).get("livello")
    limiti_turno = come_dict(come_dict(obs).get("limits"))
    max_offerte = int(numero(limiti_turno.get("max_offerte", come_dict(ctx.get("limiti")).get("max_offerte")),
                             0, MAX_OFFERTE_LETTE))
    if livello in ("arancione", "rosso"):
        # solo offerte che si pagano da sole (bonus entro la quota d'ingresso): peso nello zaino bonus + quota
        return 2 * cfg.QUOTA_INGRESSO_EUR * min(max_offerte, OFFERTE_CONTATE_IN_CRISI)
    saldi = come_lista(come_dict(previsione_cassa).get("saldi"))
    if not saldi:
        return 0.0
    rosso_ammesso = _rosso_ammesso(ctx, previsione_cassa)
    riserva = numero(semaforo_turno.get("riserva")) if livello == "giallo" else 0.0
    # a ogni saldo: il bonus totale che, pagato per la quota già scaduta a quel saldo, lascia la cassa prudente
    # sul pavimento (più la riserva col giallo)
    bonus_ammesso_a_ogni_saldo = []
    for posizione, saldo in enumerate(saldi):
        numero_saldo = posizione + 1
        pavimento_saldo = saldo["pavimento"] if rosso_ammesso else 0.0
        if livello == "giallo" and numero_saldo >= 2:   # giallo: rientro entro due saldi
            quota_pagata = 1.0
        else:
            quota_pagata = min(numero_saldo, RATE_BONUS) / RATE_BONUS
        bonus_ammesso_a_ogni_saldo.append((saldo["prudente"] - pavimento_saldo - riserva) / quota_pagata)
    budget = max(0.0, min(bonus_ammesso_a_ogni_saldo))
    bonus_max = numero(come_dict(come_dict(obs).get("limits")).get("bonus_max_eur"), 0, BONUS_MAX_LETTO_EUR)
    return min(budget, (bonus_max + cfg.QUOTA_INGRESSO_EUR) * max_offerte)


def budget_offerte(obs: dict, analisi, par: dict, membri, listino, sociale_eur: float, costo_permanenza: float,
                   ctx: dict) -> float:
    """Budget a impegni per offerte e campagne (B7): previsione rifatta con il listino deciso e il sociale del
    turno; le rate delle nuove offerte (tutte accettate) non portano la cassa prudente sotto il pavimento.
    I premi si pagano col saldo: non si tolgono dalla cassa di oggi.
    `par` e `costo_permanenza` non servono qui: ci sono perché tutte le politiche del budget hanno la stessa
    firma. Scrive in ctx["budget_impegni"] il budget, la cassa prudente minima e il livello del semaforo.
    Non solleva mai: se qualcosa si rompe il budget è zero."""
    try:
        giorni_turno = max(numero(getattr(analisi, "giorni", 1.0), 1.0, GIORNI_TURNO_MAX, 1.0), 1.0)
        premi_giorno = mercato.costo_listino(listino, membri) / giorni_turno
        previsione_cassa = previsione(obs, ctx, premi_giorno=premi_giorno, sociale_turno=sociale_eur)
        semaforo_turno = None
        if isinstance(ctx, dict) and isinstance(ctx.get("semaforo"), dict):
            semaforo_turno = ctx.get("semaforo")
        if not semaforo_turno:
            semaforo_turno = semaforo(obs, ctx)
        budget = _budget_da_previsione(obs, ctx, semaforo_turno, previsione_cassa)
        if isinstance(ctx, dict):
            ctx["budget_impegni"] = {"budget": round(budget, 2),
                                     "minima_prudente": previsione_cassa.get("minima_prudente"),
                                     "livello": semaforo_turno.get("livello")}
        return round(max(0.0, budget), 2)
    except Exception:  # noqa: BLE001
        log.exception("cassa: budget_offerte fallito")
        return 0.0
