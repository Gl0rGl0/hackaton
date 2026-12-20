"""Decisione del turno in codice. Flusso (decide):
  1. analisi.analizza: serie pulite, kWh per fascia, tariffa, valore marginale di un kWh immesso o prelevato.
  2. listino di base (listino/base.py): prezzo per fascia legato al valore marginale, con la retention.
  3. politiche (politiche.py): stabilità del listino, tetti di spesa, tetto premi, sociale, budget, offerte,
     campagne, scelte dagli interruttori USA_* o passate nel contesto.
Gemini (se attivo) sceglie solo i PARAMETRI: vedi applica_proposta.
Nessun testo libero (nota, avvisi, motivo) viene mai letto qui.
"""
from __future__ import annotations

import copy

from cer import config
from cer.comuni import numero
from cer.listino.base import costruisci_listino
from cer.mercato import GIORNI_MESE, costo_listino, membri_attesi
from cer.osservazione.analisi import Analisi, analizza, somma_solare
from cer.strategia.parametri import parametri
from cer.strategia.politiche import politiche_del_turno

memoria: dict = {}  # tra un turno e l'altro (stesso processo): sole del turno prima, ultima osservazione, info
SPENTO = config.Config()  # tutti gli interruttori spenti: comportamento del tag manche-1
CHIAVI_MANCHE_2 = ("fase", "semaforo", "meteo", "segnali", "anomalie", "errori")


def _permanenza(analisi: Analisi, par: dict, finale: bool) -> tuple[dict, float]:
    """(permanenza da giocare, suo costo nel turno in €). Nella finale le imprese hanno un premio a parte."""
    privati_eur_mese = par["permanenza_eur_mese"]
    if not finale:
        costo = privati_eur_mese * analisi.giorni / GIORNI_MESE * len(analisi.membri)
        return {"non_impresa_eur_mese": privati_eur_mese, "impresa_eur_mese": privati_eur_mese}, costo
    imprese_eur_mese = par["permanenza_imprese_eur_mese"]
    imprese = sum(1 for membro in analisi.membri if membro.get("category") == "impresa")
    privati = len(analisi.membri) - imprese
    costo = (privati_eur_mese * privati + imprese_eur_mese * imprese) * analisi.giorni / GIORNI_MESE
    return {"non_impresa_eur_mese": privati_eur_mese, "impresa_eur_mese": imprese_eur_mese}, costo


def decide(obs: dict, par: dict | None = None, ctx: dict | None = None) -> dict:
    """Decisione del turno. ctx (contesto.prepara) porta config, storia, registro, fase, meteo, previsione e
    semaforo di cassa; con ctx=None, o interruttori spenti, il comportamento è quello del tag manche-1.
    Lascia in memoria["info"] il riepilogo del turno per il diario."""
    cfg = config.da_contesto(ctx, SPENTO)
    par = parametri(par, finale=cfg.finale)
    ctx = ctx if isinstance(ctx, dict) else {"cfg": SPENTO}
    politiche = politiche_del_turno(ctx, cfg)
    sole_tutti = memoria.setdefault("sole", {})
    mid = obs.get("match_id")
    sole_per_turno = sole_tutti.setdefault(mid if isinstance(mid, str) and mid else "_", {})
    tick = int(numero(obs.get("tick")))
    analisi = analizza(obs, sole_per_turno.get(tick - 1), ctx)
    sole_per_turno[tick] = somma_solare(obs)
    memoria["ultimo_obs"] = obs
    memoria["ultimo_ctx"] = ctx
    if cfg.finale:
        from cer.strategia import finale
        if cfg.aggressiva:
            from cer.strategia import aggressiva
            # piano "presa" sempre, permanenza sopra il miglior rivale, prelievo 8-16 premiato dal primo turno
            par = aggressiva.parametri(par, obs, ctx)
            analisi = aggressiva.marginali(analisi, obs, ctx)
        else:
            # il piano dello stratega resta entro i vincoli dell'utente (apertura aggressiva)
            par = finale.vincola_piano(par, obs, ctx)
            # marginali mediati sugli ultimi turni e premio minimo sul prelievo 8-16 dall'apertura
            analisi = finale.marginali(analisi, obs, ctx)
    membri = membri_attesi(analisi, obs, ctx)

    listino, info = costruisci_listino(analisi, obs, membri, par, ctx)
    permanenza, costo_permanenza = _permanenza(analisi, par, cfg.finale)
    politiche.stabilita_listino(listino, analisi, obs, membri, par, ctx, info)
    politiche.tetti_spesa(listino, analisi, obs, membri, par, costo_permanenza, info, ctx)
    politiche.tetto_premi(listino, analisi, obs, membri, par, ctx, info)

    sociale_eur = politiche.sociale(obs, analisi, par, ctx)
    budget = politiche.budget_offerte(obs, analisi, par, membri, listino, sociale_eur, costo_permanenza, ctx)
    offerte, info_offerte = politiche.offerte(analisi, obs, membri, listino, par, budget, info, ctx)
    campagne = politiche.campagne(obs, ctx, budget, offerte)

    info.update({"giorni": round(analisi.giorni, 2), "tariffa": round(analisi.tariffa, 3),
                 "m_imm": [round(marginale, 2) for marginale in analisi.marginale_immissione],
                 "m_pre": [round(marginale, 2) for marginale in analisi.marginale_prelievo], "offerte": info_offerte,
                 "costo_listino": round(costo_listino(listino, membri), 2), "budget_offerte": round(budget, 2),
                 "parametri": par})
    if not cfg.tutto_spento:
        info["manche2"] = {chiave: ctx.get(chiave) for chiave in CHIAVI_MANCHE_2 if ctx.get(chiave) is not None}
    if cfg.finale:
        info["finale"] = {chiave: valore for chiave, valore in (ctx.get("finale") or {}).items() if chiave != "saldi"}
    memoria["info"] = info
    return {
        "listino": listino,
        "permanenza": permanenza,
        "offerte": offerte,
        "campagne": campagne,
        "sociale_eur": sociale_eur,
    }


_CHIAVI_STATO_VOLATILI = ("finale", "D_offerte", "D_camp", "D_rif_listini", "C_aperto_dal", "C_conc", "C_livelli", "C_marg")


def _salva_stato_strategia(ctx):
    info_prima = (True, copy.deepcopy(memoria["info"])) if "info" in memoria else (False, None)
    if not isinstance(ctx, dict):
        return info_prima, None, None, None
    fin_prima = (True, copy.deepcopy(ctx["finale"])) if "finale" in ctx else (False, None)
    bud_prima = (True, copy.deepcopy(ctx["budget_impegni"])) if "budget_impegni" in ctx else (False, None)
    st = ctx.get("stato")
    st_prima = {k: ((True, copy.deepcopy(st[k])) if k in st else (False, None)) for k in _CHIAVI_STATO_VOLATILI} if isinstance(st, dict) else None
    return info_prima, fin_prima, bud_prima, st_prima


def _ripristina_stato_strategia(ctx, snap) -> None:
    info_prima, fin_prima, bud_prima, st_prima = snap
    if info_prima[0]:
        memoria["info"] = info_prima[1]
    else:
        memoria.pop("info", None)
    if not isinstance(ctx, dict):
        return
    if fin_prima[0]:
        ctx["finale"] = fin_prima[1]
    else:
        ctx.pop("finale", None)
    if bud_prima[0]:
        ctx["budget_impegni"] = bud_prima[1]
    else:
        ctx.pop("budget_impegni", None)
    st = ctx.get("stato")
    if isinstance(st, dict) and st_prima is not None:
        for k, (aveva, val) in st_prima.items():
            if aveva:
                st[k] = val
            else:
                st.pop(k, None)


def applica_proposta(base: dict, proposta: dict) -> dict:
    """La proposta di Gemini contiene solo parametri: si ricalcola la decisione in codice con quelli.
    Se manca l'osservazione o qualcosa va storto si tiene la decisione di base, senza sporcare ctx o info."""
    obs = memoria.get("ultimo_obs")
    if not isinstance(obs, dict) or not isinstance(proposta, dict):
        return copy.deepcopy(base)
    ctx = memoria.get("ultimo_ctx")
    snap = _salva_stato_strategia(ctx)
    try:
        return decide(obs, proposta, ctx)
    except Exception:  # noqa: BLE001
        _ripristina_stato_strategia(ctx, snap)
        return copy.deepcopy(base)
