"""Decisione del turno in codice. Flusso (decide):
  1. analisi.analizza: serie pulite, kWh per fascia, tariffa, valore marginale m_imm / m_pre.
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
from cer.mercato import costo_listino, membri_attesi
from cer.osservazione import analisi
from cer.strategia.parametri import parametri
from cer.strategia.politiche import politiche_del_turno

memoria: dict = {}  # tra un turno e l'altro (stesso processo): sole del turno prima, ultima osservazione, info
SPENTO = config.Config()  # tutti gli interruttori spenti: comportamento del tag manche-1
CHIAVI_MANCHE_2 = ("fase", "semaforo", "meteo", "segnali", "anomalie", "errori")


def decide(obs: dict, par: dict | None = None, ctx: dict | None = None) -> dict:
    """Decisione del turno. ctx (contesto.prepara) porta config, storia, registro, fase, meteo, previsione e
    semaforo di cassa; con ctx=None, o interruttori spenti, il comportamento è quello del tag manche-1."""
    cfg = config.da_contesto(ctx, SPENTO)
    par = parametri(par, finale=cfg.finale)
    ctx = ctx if isinstance(ctx, dict) else {"cfg": SPENTO}
    pol = politiche_del_turno(ctx, cfg)
    sole = memoria.setdefault("sole", {})
    tick = int(numero(obs.get("tick")))
    a = analisi.analizza(obs, sole.get(tick - 1), ctx)
    sole[tick] = analisi.somma_solare(obs)
    memoria["ultimo_obs"] = obs
    memoria["ultimo_ctx"] = ctx
    if cfg.finale:  # il piano dello stratega resta entro i vincoli dell'utente (apertura aggressiva)
        from cer.strategia import finale as _fin
        par = _fin.vincola_piano(par, obs, ctx)
    if cfg.finale:  # marginali mediati sugli ultimi turni e premio minimo sul prelievo 8-16 dall'apertura
        from cer.strategia import finale
        a = finale.marginali(a, obs, ctx)
    membri = membri_attesi(a, obs, ctx)

    listino, info = costruisci_listino(a, obs, membri, par, ctx)
    perm = par["permanenza_eur_mese"]
    perm_costo = perm * a.giorni / 30.4 * len(a.membri)
    permanenza = {"non_impresa_eur_mese": perm, "impresa_eur_mese": perm}
    if cfg.finale:
        perm_imp = par["permanenza_imprese_eur_mese"]
        n_imp = sum(1 for m in a.membri if m.get("category") == "impresa")
        perm_costo = (perm * (len(a.membri) - n_imp) + perm_imp * n_imp) * a.giorni / 30.4
        permanenza = {"non_impresa_eur_mese": perm, "impresa_eur_mese": perm_imp}
    pol.stabilita_listino(listino, a, obs, membri, par, ctx, info)
    pol.tetti_spesa(listino, a, obs, membri, par, perm_costo, info, ctx)
    pol.tetto_premi(listino, a, obs, membri, par, ctx, info)

    soc = pol.sociale(obs, a, par, ctx)
    budget = pol.budget_offerte(obs, a, par, membri, listino, soc, perm_costo, ctx)
    offerte, info_off = pol.offerte(a, obs, membri, listino, par, budget, info, ctx)
    campagne = pol.campagne(obs, ctx, budget, offerte)

    info.update({"giorni": round(a.giorni, 2), "tariffa": round(a.tariffa, 3), "m_imm": [round(x, 2) for x in a.marginale_immissione],
                 "m_pre": [round(x, 2) for x in a.marginale_prelievo], "offerte": info_off,
                 "costo_listino": round(costo_listino(listino, membri), 2), "budget_offerte": round(budget, 2),
                 "parametri": par})
    if not cfg.tutto_spento:
        info["manche2"] = {k: ctx.get(k) for k in CHIAVI_MANCHE_2 if ctx.get(k) is not None}
    if cfg.finale:
        info["finale"] = {k: v for k, v in (ctx.get("finale") or {}).items() if k != "saldi"}
    memoria["info"] = info
    return {
        "listino": listino,
        "permanenza": permanenza,
        "offerte": offerte,
        "campagne": campagne,
        "sociale_eur": soc,
    }


def applica_proposta(base: dict, p: dict) -> dict:
    """La proposta di Gemini contiene solo parametri: si ricalcola la decisione in codice con quelli.
    Se manca l'osservazione o qualcosa va storto si tiene la decisione di base."""
    obs = memoria.get("ultimo_obs")
    if not isinstance(obs, dict) or not isinstance(p, dict):
        return copy.deepcopy(base)
    try:
        return decide(obs, p, memoria.get("ultimo_ctx"))
    except Exception:  # noqa: BLE001
        return copy.deepcopy(base)
