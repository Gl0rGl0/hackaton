"""Previsione dei prossimi tre saldi mensili in due scenari (base e prudente), con le stagioni.

Meccaniche usate (misurate sulle registrazioni della manche 1 e della prova interrotta):
- cassa[t+1] = cassa[t] + somma(movimenti[t+1]); i movimenti comprendono già il sociale del turno t.
- Il saldo del mese M arriva nel turno il cui periodo contiene l'ultimo giorno di M: acconto (QUOTA_ACCONTO
  dell'incentivo del mese), premi (listino per kWh del mese), permanenza (€/mese per membro), gestione
  (fissa + per membro), rate dei bonus (un terzo nei saldi del mese d'ingresso e dei due seguenti, solo per chi
  è ancora membro), interessi (INTERESSE_MESE sulla cassa negativa dopo il saldo).
- Quota d'ingresso: entrata a ogni turno per ogni nuovo membro.
Nessun numero di scenario: date dai calendari di match_start o da tick_start/tick_end, limiti da obs/ctx.
Nessuna funzione solleva: con dati mancanti si torna a valori prudenti.

Come si legge il modulo: `previsione` è l'unica funzione pubblica. `_tassi` misura incentivo e premi al giorno
sull'ultimo turno, `_aggiorna_storia` li ricorda turno per turno (memoria di cassa in ctx["stato"]),
`_ipotesi` raccoglie tutto quello che serve per far avanzare la cassa e `_saldi_previsti` la fa avanzare
turno per turno fino ai prossimi tre saldi.
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import date, timedelta

from cer import config, mercato
from cer.cassa.comune import (calendario, cassa_eur, entrata_turno, fine_mesi, giorni_mese, listino_obs, n_ticks,
                              pavimento, stato)
from cer.comuni import FASCE, come_dict, come_lista, data, numero
from cer.osservazione.analisi import analizza
from cer.sociale.minimo import sociale_minimo

log = logging.getLogger("cassa")

SALDI_PREVISTI = 3                  # quanti saldi mensili guarda la previsione
RATE_BONUS = 3                      # un bonus si paga in tre rate uguali, una per saldo mensile
QUOTA_IMMISSIONE_DEFAULT = 0.5      # parte dei premi pagata sull'immissione, quando non si riesce a misurarla
TICK_MAX = 10000                    # tetto largo al numero del turno
BONUS_MAX_EUR = 1e5                 # tetto largo al bonus di un membro entrato
PERMANENZA_MAX_EUR_MESE = 1000      # tetto largo al premio di permanenza per membro
RATA_MAX_CENTS = 1e9                # tetto largo al movimento "rata_bonus" dell'ultimo saldo
# dopo un riavvio la memoria dei bonus è vuota: per i primi turni visti le rate si stimano dall'ultimo saldo
TURNI_STORIA_INCOMPLETA = 6
# durata di un turno in giorni (match_start.tick_days): minimo, massimo e valore se manca
DURATA_TURNO_MIN_GIORNI, DURATA_TURNO_MAX_GIORNI, DURATA_TURNO_DEFAULT_GIORNI = 1, 60, 15

# sole stagionale: coseno sull'anno con il picco al solstizio d'estate (giorno 172, il 21 giugno)
GIORNO_PICCO_SOLARE = 172
GIORNI_ANNO = 365.0
STAGIONE_MIN = 0.05                 # il sole relativo non scende mai a zero
# rapporto fra il sole di un giorno futuro e quello del turno appena chiuso: entro questi estremi
FATTORE_STAGIONE_MIN, FATTORE_STAGIONE_MAX = 0.25, 3.0

# minimo legale del sociale sull'incentivo, con il suo margine (gli stessi valori di cer/sociale/minimo.py)
QUOTA_SOCIALE_LEGALE = 0.05
MARGINE_SOCIALE_LEGALE = 1.05


def _tassi(obs: dict, ctx: dict) -> dict:
    """Incentivo e premi al giorno (listino attuale sui kWh dell'ultimo turno). In cache per turno.
    {"inc_giorno": €/giorno di incentivo, "premi_giorno": €/giorno di premi, "quota_imm": parte dei premi
    pagata sull'immissione (0-1)}."""
    memoria = stato(ctx)
    cer = come_dict(obs.get("cer"))
    da_inizio_anno = come_dict(cer.get("year_to_date"))
    chiave = (obs.get("tick"), len(come_lista(cer.get("members"))),
              numero(da_inizio_anno.get("incentivo_maturato")), str(cer.get("listino")))
    in_cache = memoria.get("tassi_cache")
    if isinstance(in_cache, dict) and in_cache.get("chiave") == chiave:
        return in_cache["v"]
    incentivo_giorno = premi_giorno = 0.0
    quota_immissione = QUOTA_IMMISSIONE_DEFAULT
    try:
        analisi = analizza(obs, None, ctx)
        membri = mercato.membri_attesi(analisi, obs, ctx)
        giorni_turno = max(analisi.giorni, 1.0)
        incentivo_giorno = entrata_turno(analisi) / giorni_turno
        listino = listino_obs(obs)
        premi_turno = mercato.costo_listino(listino, membri)
        premi_giorno = premi_turno / giorni_turno
        premi_immissione_turno = sum(
            listino[membro["categoria"]]["immissione"][fascia] * membro["immissione"][fascia]
            for membro in membri for fascia in range(FASCE))
        if premi_turno > 0:
            quota_immissione = numero(premi_immissione_turno / premi_turno, 0.0, 1.0, QUOTA_IMMISSIONE_DEFAULT)
    except Exception:  # noqa: BLE001
        log.exception("cassa: tassi non calcolati")
    if incentivo_giorno <= 0:  # senza serie: media dell'anno finora
        inizio_turno = data(obs.get("tick_start"))
        if inizio_turno:
            giorni_trascorsi = (inizio_turno - date(inizio_turno.year, 1, 1)).days
            if giorni_trascorsi > 0:
                incentivo_giorno = numero(da_inizio_anno.get("incentivo_maturato")) / giorni_trascorsi
    tassi = {"inc_giorno": incentivo_giorno, "premi_giorno": max(0.0, premi_giorno), "quota_imm": quota_immissione}
    memoria["tassi_cache"] = {"chiave": chiave, "v": tassi}
    return tassi


def _aggiorna_storia(obs: dict, ctx: dict) -> None:
    """Registro dei bonus (dagli esiti del turno prima) e tassi giornalieri dei turni passati.
    Si aggiorna una volta sola per turno, anche se la previsione viene rifatta più volte."""
    memoria = stato(ctx)
    tick = obs.get("tick")
    if not isinstance(tick, int) or isinstance(tick, bool) or memoria.get("ultimo_tick") == tick:
        return
    memoria["ultimo_tick"] = tick
    memoria.setdefault("visto_dal", tick)
    bonus_per_membro = memoria.setdefault("bonus", {})
    esito_ultimo_turno = come_dict(come_dict(obs.get("cer")).get("last_tick"))
    for entrato in come_lista(esito_ultimo_turno.get("entrati")):
        entrato = come_dict(entrato)
        if not isinstance(entrato.get("id"), str):
            continue
        bonus_eur = numero(entrato.get("bonus_eur"), 0, BONUS_MAX_EUR)
        if bonus_eur > 0:
            bonus_per_membro[entrato["id"]] = bonus_eur
        else:
            bonus_per_membro.pop(entrato["id"], None)   # rientro spontaneo: niente rate
    inizio_turno = data(obs.get("tick_start"))
    if inizio_turno:
        tassi = _tassi(obs, ctx)
        # i kWh dell'osservazione sono quelli del turno prima: il tasso vale per i giorni prima di tick_start
        memoria.setdefault("giorni", {})[str(tick)] = {"fino": inizio_turno.isoformat(), **tassi}


def _tasso_giorno(ctx: dict, giorno: date, inizio_turno: date, tassi_attuali: dict, chiave: str) -> float:
    """Tasso del giorno: per i giorni già passati quello registrato del turno che li copriva (il primo turno
    registrato che finisce dopo quel giorno); per oggi e per il futuro, o se manca la storia, quello attuale."""
    if giorno >= inizio_turno:
        return tassi_attuali[chiave]
    copre_fino_a = None
    tasso_registrato = None
    for registrato in come_dict(stato(ctx).get("giorni")).values():
        fino_a = data(come_dict(registrato).get("fino"))
        if fino_a and fino_a > giorno and (copre_fino_a is None or fino_a < copre_fino_a):
            copre_fino_a = fino_a
            tasso_registrato = numero(registrato.get(chiave))
    return tassi_attuali[chiave] if copre_fino_a is None else tasso_registrato


def previsione(obs: dict, ctx: dict, premi_giorno: float | None = None, sociale_turno: float | None = None,
               nuovi_bonus: float = 0.0, quota_imm: float | None = None) -> dict:
    """Prossimi tre saldi mensili in due scenari.
    {"saldi": [{"data": "AAAA-MM-GG", "tick": t, "base": cassa_eur_dopo, "prudente": cassa_eur_dopo,
                "acconto": eur, "premi": eur, "rate": eur, "gestione": eur, "permanenza": eur, "pavimento": eur}],
     "minima_base": eur, "minima_prudente": eur, "acconto_mese": eur atteso del mese corrente, ...}
    premi_giorno: premi al giorno del listino deciso (default: listino attuale, entro il tetto verde).
    sociale_turno: sociale di questo turno (default: puntuale alla quota base).
    nuovi_bonus: bonus delle offerte di questo turno, tutte accettate (in tre rate).
    Non solleva mai: se manca la data del turno o il calendario, o se qualcosa si rompe, ritorna {}."""
    try:
        return _previsione(obs if isinstance(obs, dict) else {}, ctx if isinstance(ctx, dict) else {},
                           premi_giorno, sociale_turno, nuovi_bonus, quota_imm)
    except Exception:  # noqa: BLE001
        log.exception("cassa: previsione fallita")
        return {}


def _stagione(giorno: date, ampiezza: float) -> float:
    """Sole stagionale relativo (1 ± ampiezza, picco al solstizio d'estate): forma, non livello."""
    giorno_dell_anno = giorno.timetuple().tm_yday
    fase = 2 * math.pi * (giorno_dell_anno - GIORNO_PICCO_SOLARE) / GIORNI_ANNO
    return max(STAGIONE_MIN, 1.0 + ampiezza * math.cos(fase))


def _mese_dopo(giorno: date, mesi: int) -> tuple[int, int]:
    """(anno, mese) del mese che viene `mesi` mesi dopo quello di `giorno`."""
    anni_in_piu, mese_da_zero = divmod(giorno.month - 1 + mesi, 12)
    return giorno.year + anni_in_piu, mese_da_zero + 1


@dataclass(frozen=True)
class _Ipotesi:
    """Quello che serve per far avanzare la cassa da oggi ai prossimi saldi."""
    tick: int                                       # turno corrente
    inizio_turno: date                              # primo giorno del turno corrente
    cassa_eur: float                                # cassa di oggi
    tassi: dict                                     # come _tassi, con i premi al giorno previsti da questo turno
    sociale_turno: float                            # sociale versato in questo turno (€)
    ingressi_spontanei: int                         # entrati senza bonus nell'ultimo turno
    gestione_mese_eur: float                        # costo di gestione a ogni saldo
    permanenza_mese_eur: float                      # premi di permanenza a ogni saldo
    rate_per_mese: dict[tuple[int, int], float]     # rate dei bonus già accettati, per (anno, mese) del saldo
    nuovi_bonus: float                              # bonus delle offerte di questo turno (€, in tre rate)
    stagione_riferimento: float                     # sole stagionale del turno appena chiuso


def _premi_giorno_previsti(cfg: config.Config, ctx: dict, inizio_turno: date, tassi_misurati: dict,
                           premi_giorno: float | None) -> float:
    """Premi al giorno da questo turno in poi: quelli del listino deciso se sono dati, altrimenti quelli del
    listino attuale entro il tetto verde (una quota dell'acconto atteso, più stretta d'inverno e in presa)."""
    inverno = inizio_turno.month < 3 or come_dict(ctx).get("fase") == "presa"
    quota_premi_su_acconto = cfg.PREMI_SU_ACCONTO_INVERNO if inverno else cfg.PREMI_SU_ACCONTO
    if premi_giorno is None:
        # si suppone che il tetto verde dei premi venga applicato da questo turno
        tetto_verde = quota_premi_su_acconto * cfg.QUOTA_ACCONTO * tassi_misurati["inc_giorno"]
        return min(tassi_misurati["premi_giorno"], tetto_verde)
    return max(0.0, numero(premi_giorno))


def _permanenza_mese(cer: dict, membri: list[dict]) -> float:
    """Premi di permanenza pagati a ogni saldo (€/mese per membro, diversi per imprese e non imprese)."""
    imprese = sum(1 for membro in membri if membro.get("category") == "impresa")
    non_imprese = len(membri) - imprese
    permanenza = come_dict(cer.get("permanenza"))
    return (numero(permanenza.get("non_impresa_eur_mese"), 0, PERMANENZA_MAX_EUR_MESE) * non_imprese
            + numero(permanenza.get("impresa_eur_mese"), 0, PERMANENZA_MAX_EUR_MESE) * imprese)


def _rate_bonus_per_mese(membri: list[dict], bonus_per_membro: dict) -> dict[tuple[int, int], float]:
    """Rate dei bonus già accettati, per (anno, mese) del saldo: un terzo nel mese d'ingresso e nei due
    seguenti, solo per chi è ancora membro."""
    rate_per_mese: dict[tuple[int, int], float] = {}
    for membro in membri:
        bonus_eur = bonus_per_membro.get(membro.get("id"))
        membro_dal = data(membro.get("since"))
        if bonus_eur and membro_dal:
            for mesi_dopo in range(RATE_BONUS):
                mese = _mese_dopo(membro_dal, mesi_dopo)
                rate_per_mese[mese] = rate_per_mese.get(mese, 0.0) + bonus_eur / RATE_BONUS
    return rate_per_mese


def _aggiungi_rate_stimate(rate_per_mese: dict, inizio_turno: date, rata_ultimo_saldo_cents) -> None:
    """Storia incompleta (riavvio): le rate dell'ultimo saldo calano di un terzo al mese."""
    rata_eur = abs(numero(rata_ultimo_saldo_cents, -RATA_MAX_CENTS, RATA_MAX_CENTS)) / 100
    for mesi_dopo, quota_residua in enumerate((2 / 3, 1 / 3)):
        mese = _mese_dopo(inizio_turno, mesi_dopo)
        rate_per_mese[mese] = rate_per_mese.get(mese, 0.0) + rata_eur * quota_residua


def _rate_nuove_al_saldo(nuovi_bonus, numero_saldo: int) -> float:
    """Rata dei bonus di questo turno pagata al saldo numero `numero_saldo` (1 = il prossimo): la differenza
    fra quanto è stato pagato fino a quel saldo e fino al saldo prima; dal quarto saldo in poi è zero."""
    pagato_fin_qui = numero(nuovi_bonus) * min(numero_saldo, RATE_BONUS) / RATE_BONUS
    pagato_prima = numero(nuovi_bonus) * min(numero_saldo - 1, RATE_BONUS) / RATE_BONUS
    return pagato_fin_qui - pagato_prima


def _ipotesi(cfg: config.Config, obs: dict, ctx: dict, inizio_turno: date, premi_giorno, sociale_turno,
             nuovi_bonus, quota_imm: float | None = None) -> _Ipotesi:
    """Legge dall'osservazione e dalla memoria di cassa tutte le ipotesi della previsione."""
    cer = come_dict(obs.get("cer"))
    tassi_misurati = _tassi(obs, ctx)
    tassi = dict(tassi_misurati)
    tassi["premi_giorno"] = _premi_giorno_previsti(cfg, ctx, inizio_turno, tassi_misurati, premi_giorno)
    if quota_imm is not None:
        tassi["quota_imm"] = numero(quota_imm, 0.0, 1.0, QUOTA_IMMISSIONE_DEFAULT)

    membri = [membro for membro in come_lista(cer.get("members")) if isinstance(membro, dict)]
    permanenza_mese_eur = _permanenza_mese(cer, membri)
    gestione_mese_eur = cfg.GESTIONE_FISSA_MESE + cfg.GESTIONE_MEMBRO_MESE * len(membri)

    # rate dei bonus già accettati, per mese (chi è ancora membro)
    memoria = stato(ctx)
    bonus_per_membro = come_dict(memoria.get("bonus"))
    rate_per_mese = _rate_bonus_per_mese(membri, bonus_per_membro)
    esito_ultimo_turno = come_dict(cer.get("last_tick"))
    movimenti = come_dict(esito_ultimo_turno.get("movimenti_cents"))
    tick = int(numero(obs.get("tick"), 0, TICK_MAX))
    visto_dal = int(numero(memoria.get("visto_dal"), 0, TICK_MAX, tick))
    storia_incompleta = tick - visto_dal < TURNI_STORIA_INCOMPLETA and visto_dal > 1
    if storia_incompleta and movimenti.get("rata_bonus") is not None and not memoria.get("bonus_pre_riavvio"):
        rata_eur = abs(numero(movimenti.get("rata_bonus"), -RATA_MAX_CENTS, RATA_MAX_CENTS)) / 100
        prev_m = inizio_turno.replace(day=1) - timedelta(days=1)
        coperto = rate_per_mese.get((prev_m.year, prev_m.month), 0.0)
        residuo = max(0.0, rata_eur - coperto)
        if residuo > 0:
            memoria["bonus_pre_riavvio"] = (inizio_turno.year, inizio_turno.month, residuo)
    pre_r = memoria.get("bonus_pre_riavvio")
    if isinstance(pre_r, tuple) and len(pre_r) == 3:
        py, pm, pr = pre_r
        for k, f in enumerate((2 / 3, 1 / 3)):
            y, mm = divmod(pm - 1 + k, 12)
            rate_per_mese[(py + y, mm + 1)] = rate_per_mese.get((py + y, mm + 1), 0.0) + pr * f
    ingressi_spontanei = sum(1 for entrato in come_lista(esito_ultimo_turno.get("entrati"))
                             if numero(come_dict(entrato).get("bonus_eur")) <= 0)

    if sociale_turno is None:
        da_inizio_anno = come_dict(cer.get("year_to_date"))
        sociale_puntuale = (cfg.QUOTA_SOCIALE_BASE * numero(da_inizio_anno.get("incentivo_maturato"))
                            - numero(da_inizio_anno.get("sociale")))
        sociale_turno = max(sociale_minimo(obs), sociale_puntuale)

    # stagioni: i tassi misurati valgono per il turno appena chiuso; nei giorni futuri incentivo e premi
    # sull'immissione seguono il sole stagionale (la prova di cer_05 è finita insolvente perché la previsione
    # non vedeva il crollo dell'acconto di novembre e dicembre)
    durata_turno_giorni = numero(come_dict(come_dict(ctx).get("match_start")).get("tick_days"),
                                 DURATA_TURNO_MIN_GIORNI, DURATA_TURNO_MAX_GIORNI, DURATA_TURNO_DEFAULT_GIORNI)
    meta_turno_scorso = inizio_turno - timedelta(days=int(durata_turno_giorni / 2))
    return _Ipotesi(
        tick=tick, inizio_turno=inizio_turno, cassa_eur=cassa_eur(obs), tassi=tassi, sociale_turno=sociale_turno,
        ingressi_spontanei=ingressi_spontanei, gestione_mese_eur=gestione_mese_eur,
        permanenza_mese_eur=permanenza_mese_eur, rate_per_mese=rate_per_mese, nuovi_bonus=nuovi_bonus,
        stagione_riferimento=_stagione(meta_turno_scorso, cfg.STAGIONE_AMPIEZZA))


def _incentivo_e_premi_mese(cfg: config.Config, ctx: dict, fine_mese: date, ipotesi: _Ipotesi,
                            quota_immissione: float) -> tuple[float, float]:
    """Incentivo e premi (€) del mese che finisce in `fine_mese`, sommati giorno per giorno. Per i giorni
    passati valgono i tassi registrati; per quelli futuri i tassi attuali seguono il sole stagionale:
    l'incentivo per intero, i premi solo per la parte pagata sull'immissione."""
    incentivo_mese = premi_mese = 0.0
    giorno = fine_mese.replace(day=1)
    while giorno <= fine_mese:
        fattore_stagione = 1.0
        if giorno >= ipotesi.inizio_turno:
            rapporto_sole = _stagione(giorno, cfg.STAGIONE_AMPIEZZA) / ipotesi.stagione_riferimento
            fattore_stagione = min(FATTORE_STAGIONE_MAX, max(FATTORE_STAGIONE_MIN, rapporto_sole))
        incentivo_giorno = _tasso_giorno(ctx, giorno, ipotesi.inizio_turno, ipotesi.tassi, "inc_giorno")
        incentivo_mese += incentivo_giorno * fattore_stagione
        premi_giorno = _tasso_giorno(ctx, giorno, ipotesi.inizio_turno, ipotesi.tassi, "premi_giorno")
        premi_mese += premi_giorno * (1.0 - quota_immissione + quota_immissione * fattore_stagione)
        giorno += timedelta(days=1)
    return incentivo_mese, premi_mese


def _saldi_previsti(cfg: config.Config, ctx: dict, turni: list[tuple[int, date, date]],
                    ipotesi: _Ipotesi) -> list[dict]:
    """Fa avanzare la cassa turno per turno nei due scenari e ritorna i prossimi saldi mensili (al più tre).
    A ogni turno escono il sociale ed entrano le quote d'ingresso; a ogni fine mese dentro il turno arriva il
    saldo: acconto meno premi, rate dei bonus, gestione e permanenza, poi gli interessi sulla cassa negativa."""
    inc_giorno = ipotesi.tassi["inc_giorno"]
    quota_immissione = numero(ipotesi.tassi.get("quota_imm"), 0.0, 1.0, QUOTA_IMMISSIONE_DEFAULT)
    # scenario prudente (maltempo): acconto × ACCONTO_PRUDENTE; calano anche i premi sull'immissione e il
    # sociale futuro (legato all'incentivo), non i premi sul prelievo
    calo_prudente = 1.0 - cfg.ACCONTO_PRUDENTE
    fattore_premi_prudente = 1.0 - calo_prudente * quota_immissione
    cassa_base = cassa_prudente = ipotesi.cassa_eur
    saldi: list[dict] = []
    for tick_turno, inizio, fine in turni:
        giorni_turno = (fine - inizio).days + 1
        turno_corrente = tick_turno == ipotesi.tick
        if turno_corrente:
            sociale_eur = numero(ipotesi.sociale_turno)
        else:
            sociale_eur = cfg.QUOTA_SOCIALE_BASE * inc_giorno * giorni_turno
        quote_ingresso = cfg.QUOTA_INGRESSO_EUR * ipotesi.ingressi_spontanei if turno_corrente else 0.0
        cassa_base += quote_ingresso - sociale_eur
        # sotto stress il sociale futuro scende al minimo legale (è quello che fa il semaforo arancione)
        sociale_minimo_futuro = (MARGINE_SOCIALE_LEGALE * QUOTA_SOCIALE_LEGALE * inc_giorno * giorni_turno
                                 * cfg.ACCONTO_PRUDENTE)
        cassa_prudente -= sociale_eur if turno_corrente else min(sociale_eur, sociale_minimo_futuro)
        for fine_mese in fine_mesi(inizio, fine):
            incentivo_mese, premi_mese = _incentivo_e_premi_mese(cfg, ctx, fine_mese, ipotesi, quota_immissione)
            acconto = cfg.QUOTA_ACCONTO * incentivo_mese
            rate = ipotesi.rate_per_mese.get((fine_mese.year, fine_mese.month), 0.0)
            rate_nuove = _rate_nuove_al_saldo(ipotesi.nuovi_bonus, numero_saldo=len(saldi) + 1)
            uscite = rate + rate_nuove + ipotesi.gestione_mese_eur + ipotesi.permanenza_mese_eur
            cassa_base += acconto - premi_mese - uscite
            cassa_prudente += cfg.ACCONTO_PRUDENTE * acconto - premi_mese * fattore_premi_prudente - uscite
            interessi_base = cfg.INTERESSE_MESE * max(0.0, -cassa_base)
            interessi_prudente = cfg.INTERESSE_MESE * max(0.0, -cassa_prudente)
            cassa_base -= interessi_base
            cassa_prudente -= interessi_prudente
            saldi.append({
                "data": fine_mese.isoformat(), "tick": tick_turno,
                "base": round(cassa_base, 2), "prudente": round(cassa_prudente, 2),
                "acconto": round(acconto, 2), "premi": round(premi_mese, 2), "rate": round(rate + rate_nuove, 2),
                "gestione": round(ipotesi.gestione_mese_eur, 2),
                "permanenza": round(ipotesi.permanenza_mese_eur, 2),
                "interessi": round(interessi_prudente, 2), "pavimento": pavimento(ctx, fine_mese)})
        if len(saldi) >= SALDI_PREVISTI:
            break
    return saldi[:SALDI_PREVISTI]


def _cassa_dopo_ultimo_saldo(saldi: list[dict], turni: list[tuple[int, date, date]], obs: dict, ctx: dict):
    """Cassa (scenario base) dopo l'ultimo saldo della partita, se è nell'orizzonte (dicembre all'ultimo
    turno); None se l'ultimo saldo previsto non è quello dell'ultimo turno."""
    if not saldi or not turni:
        return None
    ultimo_tick_in_calendario = turni[-1][0]
    if (saldi[-1]["tick"] == ultimo_tick_in_calendario and n_ticks(obs, ctx)
            and ultimo_tick_in_calendario >= n_ticks(obs, ctx) - 1):
        return saldi[-1]["base"]
    return None


def _previsione(obs: dict, ctx: dict, premi_giorno, sociale_turno, nuovi_bonus,
                quota_imm: float | None = None) -> dict:
    """La previsione vera e propria (può sollevare: `previsione` la protegge)."""
    cfg = config.da_contesto(ctx)
    _aggiorna_storia(obs, ctx)
    inizio_turno = data(obs.get("tick_start"))
    turni = calendario(obs, ctx)
    if inizio_turno is None or not turni:
        return {}
    ipotesi = _ipotesi(cfg, obs, ctx, inizio_turno, premi_giorno, sociale_turno, nuovi_bonus, quota_imm)
    saldi = _saldi_previsti(cfg, ctx, turni, ipotesi)

    inc_giorno = ipotesi.tassi["inc_giorno"]
    acconto_mese = cfg.QUOTA_ACCONTO * inc_giorno * giorni_mese(inizio_turno)
    saldo_nel_mese_corrente = bool(saldi) and saldi[0]["data"][:7] == inizio_turno.isoformat()[:7]
    if saldo_nel_mese_corrente:
        acconto_mese = saldi[0]["acconto"]
    elif saldi:
        rapporto_sole = _stagione(inizio_turno, cfg.STAGIONE_AMPIEZZA) / ipotesi.stagione_riferimento
        acconto_mese *= min(FATTORE_STAGIONE_MAX, max(FATTORE_STAGIONE_MIN, rapporto_sole))
    return {
        "saldi": saldi,
        "minima_base": round(min([ipotesi.cassa_eur] + [saldo["base"] for saldo in saldi]), 2),
        "minima_prudente": round(min([ipotesi.cassa_eur] + [saldo["prudente"] for saldo in saldi]), 2),
        "acconto_mese": round(acconto_mese, 2),
        "inc_giorno": round(inc_giorno, 2),
        "premi_giorno": round(ipotesi.tassi["premi_giorno"], 2),
        "sociale_turno": round(numero(ipotesi.sociale_turno), 2),
        "cassa": round(ipotesi.cassa_eur, 2),
        # cassa dopo l'ultimo saldo della partita, se è nell'orizzonte (dicembre all'ultimo turno)
        "dopo_ultimo_saldo_base": _cassa_dopo_ultimo_saldo(saldi, turni, obs, ctx),
    }
