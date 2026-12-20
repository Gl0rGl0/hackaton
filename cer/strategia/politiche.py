"""Politiche della strategia (pattern Strategy): ogni area della decisione ha una politica intercambiabile e la
decisione del turno (decisione.py) chiama solo l'interfaccia, senza sapere quale politica c'è dietro.

    stabilita_listino  come il listino si muove rispetto al turno prima (calo massimo, tenuta, limiti per voce)
    tetti_spesa        tetto di spesa sull'incentivo atteso e regola del 55% per le imprese
    tetto_premi        tetto ai premi sull'acconto atteso e tagli del semaforo (la politica dei premi)
    sociale            quanto versare al fondo sociale
    budget_offerte     quanto si può impegnare in bonus e campagne
    offerte            a chi fare un'offerta e con che bonus
    campagne           campagne di marketing

`politiche_da_config(cfg)` compone le politiche dagli interruttori USA_* (è il comportamento in gara);
`MANCHE_1` è la strategia aggressiva della manche 1 (tutti gli interruttori spenti). Per provarne una nuova
basta comporla, per esempio `dataclasses.replace(MANCHE_1, tetto_premi=mio_tetto)`, e passarla nel contesto
del turno come ctx["politiche"]: il resto del codice non cambia.

Gli adattatori qui sotto chiamano la funzione attraverso il suo modulo (furto.scegli, non una copia presa
all'import), così un test può sostituire la funzione del modulo e la politica la usa.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from cer import cassa, config
from cer.listino import base as listino_base
from cer.listino import premi, prezzi
from cer.offerte import base as offerte_base
from cer.offerte import campagne, furto
from cer.sociale import a_rate, puntuale

# ------------------------------------------------------------------ firme delle politiche
# (listino, analisi, obs, membri, par, ctx, info) -> None: modificano il listino sul posto e annotano info
PoliticaListino = Callable[..., None]
# (listino, analisi, obs, membri, par, perm_costo, info, ctx) -> None
PoliticaTetti = Callable[..., None]
# (obs, analisi, par, ctx) -> euro al fondo sociale
PoliticaSociale = Callable[..., float]
# (obs, analisi, par, membri, listino, sociale_eur, perm_costo, ctx) -> euro per bonus e campagne
PoliticaBudget = Callable[..., float]
# (analisi, obs, membri, listino, par, budget, info_listino, ctx) -> (offerte, info)
PoliticaOfferte = Callable[..., tuple]
# (obs, ctx, budget, offerte) -> campagne, con il budget rimasto dopo le offerte
PoliticaCampagne = Callable[..., list]


@dataclass(frozen=True)
class Politiche:
    stabilita_listino: PoliticaListino
    tetti_spesa: PoliticaTetti
    tetto_premi: PoliticaListino
    sociale: PoliticaSociale
    budget_offerte: PoliticaBudget
    offerte: PoliticaOfferte
    campagne: PoliticaCampagne
    nome: str = ""


# ------------------------------------------------------------------ listino

def listino_ammorbidito(listino, analisi, obs, membri, par, ctx, info) -> None:
    """Manche 1: il listino non scende più del 25% a turno."""
    listino_base.ammorbidisci(listino, obs)


def listino_tenuta_e_limiti(listino, analisi, obs, membri, par, ctx, info) -> None:
    """Manche 2 (USA_APERTURA): obiettivo di partenza, tenuta e retention, poi −15%/+30% per voce.
    La stabilità viene PRIMA dei tetti: i tetti di spesa, la regola del 55% e il semaforo vincono sempre sul
    pavimento di tenuta e sul limite di calo (misurato col libro di cassa: con il limite dopo i tetti
    l'immissione estiva restava alta e la cassa chiudeva la manche 1 a −146.000 €)."""
    prezzi.obiettivo(listino, analisi, obs, membri, par, ctx, info)
    prezzi.limita_variazione(listino, obs, ctx, info)


def tetti_quota_incentivo(listino, analisi, obs, membri, par, perm_costo, info, ctx) -> None:
    listino_base.applica_tetti(listino, analisi, obs, membri, par, perm_costo, info, ctx)


def nessun_tetto_premi(listino, analisi, obs, membri, par, ctx, info) -> None:
    """Manche 1: nessun tetto sull'acconto (restano i tetti di spesa)."""


def tetto_premi_su_acconto(listino, analisi, obs, membri, par, ctx, info) -> None:
    """Manche 2 (USA_CRISI): premi entro PREMI_SU_ACCONTO dell'acconto atteso, tagli del semaforo."""
    premi.tetto_premi(listino, analisi, obs, membri, par, ctx, info)


# ------------------------------------------------------------------ sociale

def sociale_a_rate(obs, analisi, par, ctx) -> float:
    return a_rate.sociale(obs, analisi, par, ctx)


def sociale_puntuale(obs, analisi, par, ctx) -> float:
    return puntuale.sociale(obs, analisi, par, ctx)


# ------------------------------------------------------------------ offerte e campagne

def budget_quota_disponibile(obs, analisi, par, membri, listino, sociale_eur, perm_costo, ctx) -> float:
    return offerte_base.budget(obs, analisi, par, membri, listino, sociale_eur, perm_costo, ctx)


def budget_a_impegni(obs, analisi, par, membri, listino, sociale_eur, perm_costo, ctx) -> float:
    return cassa.budget_offerte(obs, analisi, par, membri, listino, sociale_eur, perm_costo, ctx)


def offerte_a_zaino(analisi, obs, membri, listino, par, budget, info_listino, ctx):
    return offerte_base.scegli(analisi, obs, membri, listino, par, budget, info_listino["fase2"], ctx)


def offerte_sul_valore(analisi, obs, membri, listino, par, budget, info_listino, ctx):
    """Manche 2 (USA_FURTO): valore in avanti, soglia di vantaggio, tetto al membro."""
    return furto.scegli(analisi, obs, membri, listino, par, budget, ctx)


def nessuna_campagna(obs, ctx, budget, offerte) -> list:
    return []


def campagne_in_sonda(obs, ctx, budget, offerte) -> list:
    """Manche 2 (USA_CAMPAGNE): campagne in sonda con il budget che le offerte non hanno usato."""
    spesa_offerte = sum(offerta["bonus_eur"] for offerta in offerte)
    return campagne.decidi(obs, ctx, max(0.0, budget - spesa_offerte))


# ------------------------------------------------------------------ composizioni

MANCHE_1 = Politiche(
    stabilita_listino=listino_ammorbidito,
    tetti_spesa=tetti_quota_incentivo,
    tetto_premi=nessun_tetto_premi,
    sociale=sociale_a_rate,
    budget_offerte=budget_quota_disponibile,
    offerte=offerte_a_zaino,
    campagne=nessuna_campagna,
    nome="manche-1",
)


def _finale() -> Politiche:
    from cer.strategia import finale
    return Politiche(
        stabilita_listino=finale.listino_finale,
        tetti_spesa=finale.tetti_finale,
        tetto_premi=finale.nessun_tetto,
        sociale=finale.sociale_finale,
        budget_offerte=finale.budget_finale,
        offerte=finale.offerte_finale,
        campagne=finale.nessuna_campagna,
        nome="finale",
    )


def _aggressiva() -> Politiche:
    """La finale con tetti, pareggio e offerte di cer/strategia/aggressiva.py (branch what-if)."""
    import dataclasses
    from cer.strategia import aggressiva
    return dataclasses.replace(_finale(), tetti_spesa=aggressiva.tetti_aggressiva,
                               offerte=aggressiva.offerte_aggressiva, nome="aggressiva")


def politiche_da_config(cfg: config.Config) -> Politiche:
    """Le politiche scelte da STRATEGIA=aggressiva o finale, altrimenti dagli interruttori USA_* (tutti spenti =
    MANCHE_1)."""
    if cfg.aggressiva:
        return _aggressiva()
    if cfg.finale:
        return _finale()
    return Politiche(
        stabilita_listino=listino_tenuta_e_limiti if cfg.USA_APERTURA else listino_ammorbidito,
        tetti_spesa=tetti_quota_incentivo,
        tetto_premi=tetto_premi_su_acconto if cfg.USA_CRISI else nessun_tetto_premi,
        sociale=sociale_puntuale if cfg.USA_SOCIALE else sociale_a_rate,
        budget_offerte=budget_a_impegni if cfg.USA_CRISI else budget_quota_disponibile,
        offerte=offerte_sul_valore if cfg.USA_FURTO else offerte_a_zaino,
        campagne=campagne_in_sonda if cfg.USA_CAMPAGNE else nessuna_campagna,
        nome="da interruttori",
    )


def politiche_del_turno(ctx: dict | None, cfg: config.Config) -> Politiche:
    """Le politiche passate nel contesto (ctx["politiche"]), altrimenti quelle degli interruttori."""
    passate = ctx.get("politiche") if isinstance(ctx, dict) else None
    return passate if isinstance(passate, Politiche) else politiche_da_config(cfg)
