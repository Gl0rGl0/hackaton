"""Utilità di cassa condivise: cassa e fido dell'osservazione, calendario dei turni, fine mese, pavimento del ponte
di inizio anno, incentivo atteso del turno, memoria di cassa nel contesto."""
from __future__ import annotations

import calendar
from datetime import date, timedelta

from cer import config
from cer.comuni import CATEGORIE, FASCE, come_dict, come_lista, data, numero

# Fido in euro quando non lo dicono né l'osservazione né match_start (il valore visto in tutte le partite).
FIDO_SE_MANCA_EUR = 7500.0
# Estremi entro cui si leggono cassa (in centesimi) e fido (in euro): solo per scartare valori assurdi.
CASSA_CENTESIMI_MAX = 1e12
FIDO_MAX_EUR = 1e7
# Numero di turno più alto che si accetta di leggere (tick e n_ticks).
TICK_MAX = 10000
# Il calendario sintetico (quando match_start non lo dà) si ferma a fine anno e comunque a questi turni.
TURNI_SINTETICI_MAX = 60
# Le due voci del listino di ogni categoria: premio per kWh immesso e per kWh prelevato.
CANALI = ("immissione", "prelievo")
# Valore più alto, in €/kWh, a cui si legge una voce del listino in vigore.
LISTINO_LETTO_MAX_EUR_KWH = 10
ORE_AL_GIORNO = 24

# Un turno del calendario: (tick, primo giorno, ultimo giorno).
Turno = tuple[int, date, date]


def stato(ctx) -> dict:
    """Memoria di cassa della partita, in ctx["stato"]["cassa"] (creata se manca); senza contesto un dict a perdere.

    La usano previsione, semaforo e tetto ai premi per ricordare da un turno all'altro bonus promessi, tassi,
    ultimo semaforo."""
    if not isinstance(ctx, dict):
        return {}
    stato_partita = ctx.get("stato")
    if not isinstance(stato_partita, dict):
        stato_partita = ctx["stato"] = {}
    memoria_cassa = stato_partita.get("cassa")
    if not isinstance(memoria_cassa, dict):
        memoria_cassa = stato_partita["cassa"] = {"bonus": {}, "ytd": {}, "tassi": {}, "sem": {}}
    return memoria_cassa


def fine_mese(giorno: date) -> date:
    """Ultimo giorno del mese di `giorno`."""
    return giorno.replace(day=calendar.monthrange(giorno.year, giorno.month)[1])


def giorni_mese(giorno: date) -> int:
    """Quanti giorni ha il mese di `giorno`."""
    return calendar.monthrange(giorno.year, giorno.month)[1]


def data_mese_giorno(mese_giorno, anno: int) -> date | None:
    """Data dell'anno dato da un testo "MM-GG" (es. "04-30"); il giorno non supera la fine del mese.
    None se il testo non si legge."""
    try:
        mese, giorno = (int(parte) for parte in str(mese_giorno).strip().split("-")[:2])
        return date(anno, mese, min(giorno, calendar.monthrange(anno, mese)[1]))
    except (TypeError, ValueError):
        return None


def cassa_eur(obs) -> float:
    """Cassa della CER in euro (negativa quando si usa il fido); zero se manca."""
    cassa_centesimi = come_dict(come_dict(obs).get("cer")).get("cash_cents")
    return numero(cassa_centesimi, -CASSA_CENTESIMI_MAX, CASSA_CENTESIMI_MAX) / 100


def fido_eur(obs, ctx) -> float:
    """Fido in euro: dai limits del turno, altrimenti dai limiti del contesto, altrimenti da match_start,
    altrimenti FIDO_SE_MANCA_EUR."""
    limiti_contesto = come_dict(come_dict(ctx).get("limiti"))
    fido = come_dict(come_dict(obs).get("limits")).get("fido_eur", limiti_contesto.get("fido_eur"))
    if fido is None:
        limiti_match_start = come_dict(come_dict(come_dict(ctx).get("match_start")).get("limits"))
        fido = limiti_match_start.get("fido_eur")
    return numero(fido, 0.0, FIDO_MAX_EUR, FIDO_SE_MANCA_EUR) if fido is not None else FIDO_SE_MANCA_EUR


def n_ticks(obs, ctx) -> int:
    """Numero di turni della partita, dall'osservazione o da match_start; zero se non si sa."""
    turni = numero(come_dict(obs).get("n_ticks"), 1, TICK_MAX, 0)
    if not turni:
        turni = numero(come_dict(come_dict(ctx).get("match_start")).get("n_ticks"), 1, TICK_MAX, 0)
    return int(turni) if turni else 0


def ultimo_turno(obs, ctx) -> bool:
    """True se questo è l'ultimo turno della partita (False se non si sa quanti turni sono)."""
    turni = n_ticks(obs, ctx)
    return bool(turni) and int(numero(come_dict(obs).get("tick"), 0, TICK_MAX)) >= turni - 1


def _turni_da_match_start(ctx, tick_corrente: int) -> list[Turno]:
    """Turni del calendario di match_start dal corrente in poi, in ordine; le voci illeggibili si saltano."""
    turni = []
    for voce in come_lista(come_dict(come_dict(ctx).get("match_start")).get("calendar")):
        voce = come_dict(voce)
        tick, inizio, fine = voce.get("tick"), data(voce.get("from")), data(voce.get("to"))
        tick_intero = isinstance(tick, int) and not isinstance(tick, bool)
        if tick_intero and inizio and fine and fine >= inizio and tick >= tick_corrente:
            turni.append((tick, inizio, fine))
    turni.sort()
    return turni


def _turni_sintetici(tick_corrente: int, inizio: date, fine: date, numero_turni: int) -> list[Turno]:
    """Calendario ricostruito dal turno corrente: turni uno dopo l'altro, lunghi come questo, fino all'ultimo
    turno (se si sa qual è) o a fine anno."""
    turni = [(tick_corrente, inizio, fine)]
    durata_giorni = (fine - inizio).days + 1
    fine_anno = date(inizio.year, 12, 31)
    tick, fine_precedente = tick_corrente, fine
    while ((not numero_turni or tick < numero_turni - 1) and fine_precedente < fine_anno
           and len(turni) < TURNI_SINTETICI_MAX):
        tick += 1
        inizio_turno = fine_precedente + timedelta(days=1)
        fine_precedente = min(inizio_turno + timedelta(days=durata_giorni - 1), fine_anno)
        turni.append((tick, inizio_turno, fine_precedente))
    return turni


def calendario(obs, ctx) -> list[Turno]:
    """Turni dal corrente all'ultimo: (tick, inizio, fine). Da match_start se c'è, altrimenti sintetici."""
    tick = int(numero(come_dict(obs).get("tick"), 0, TICK_MAX))
    numero_turni = n_ticks(obs, ctx)
    turni = _turni_da_match_start(ctx, tick)
    inizio, fine = data(come_dict(obs).get("tick_start")), data(come_dict(obs).get("tick_end"))
    turno_leggibile = inizio and fine and fine >= inizio
    calendario_coerente = bool(turni) and turni[0][0] == tick and turni[0][1] == inizio
    if turno_leggibile and not calendario_coerente:
        # calendario assente o non coerente: si sintetizza dal turno corrente
        turni = _turni_sintetici(tick, inizio, fine, numero_turni)
    return turni


def fine_mesi(inizio: date, fine: date) -> list[date]:
    """Gli ultimi giorni di mese che cadono fra `inizio` e `fine` (compresi), in ordine."""
    ultimi_giorni = []
    ultimo_giorno = fine_mese(inizio)
    while ultimo_giorno <= fine:
        ultimi_giorni.append(ultimo_giorno)
        ultimo_giorno = fine_mese(ultimo_giorno + timedelta(days=1))
    return ultimi_giorni


def pavimento(ctx, giorno: date | None) -> float:
    """−PONTE_FIDO_INIZIO_EUR fino a PONTE_FINO_AL (mese-giorno, nell'anno della partita), poi zero."""
    cfg = config.da_contesto(ctx)
    if giorno is None:
        return 0.0
    fine_ponte = data_mese_giorno(cfg.PONTE_FINO_AL, giorno.year)
    if fine_ponte is None:
        return 0.0
    return -abs(cfg.PONTE_FIDO_INIZIO_EUR) if giorno <= fine_ponte else 0.0


def entrata_turno(analisi) -> float:
    """Incentivo atteso nel turno, in euro (stessa formula di listino.base.applica_tetti): tariffa × kWh condivisi
    osservati, riportati dalle ore osservate a tutte le ore del turno. Zero se l'analisi non si legge."""
    try:
        ore_turno_su_osservate = analisi.giorni * ORE_AL_GIORNO / max(analisi.ore_osservate, 1)
        return max(0.0, analisi.tariffa * sum(analisi.condivisa_per_fascia) * ore_turno_su_osservate)
    except Exception:  # noqa: BLE001
        return 0.0


def _serie_per_fascia(valori) -> list[float]:
    """Una voce del listino come FASCE numeri fra 0 e LISTINO_LETTO_MAX_EUR_KWH (zeri dove mancano)."""
    lunga_giusta = (come_lista(valori) + [0.0] * FASCE)[:FASCE]
    return [numero(valore, 0, LISTINO_LETTO_MAX_EUR_KWH) for valore in lunga_giusta]


def listino_obs(obs) -> dict:
    """Listino in vigore letto dall'osservazione: {categoria: {"immissione": [...], "prelievo": [...]}} in €/kWh,
    sempre completo e con numeri finiti."""
    listino = come_dict(come_dict(obs.get("cer")).get("listino"))
    letto = {}
    for categoria in CATEGORIE:
        voci = come_dict(listino.get(categoria))
        letto[categoria] = {canale: _serie_per_fascia(voci.get(canale)) for canale in CANALI}
    return letto
