"""La campana (piano-manche-finale.md, sezione 3): energia condivisa ora per ora da oggi a fine partita.

    C(S) = somma sui mesi rimasti m, sui giorni, sulle 24 ore h di min(I[m,h](S), P[m,h](S))

I e P vengono dal profilo orario medio dei membri nel turno osservato; l'immissione segue la forma solare del
mese (meteo.forma), il prelievo resta quello misurato. Un fattore di taratura riporta il minimo dei profili medi
al condiviso orario vero del turno (il minimo delle medie sovrastima: i giorni di sole e di pioggia si mescolano).

Serve a dare un valore in avanti a un candidato (quanto alza C se entra): un consumatore di giorno vale poco
d'inverno e molto da aprile, un produttore il contrario. Solo numeri, nessun testo libero. Puro Python.
"""
from __future__ import annotations

import calendar
import logging
from dataclasses import dataclass
from datetime import date, timedelta

from cer.comuni import FASCE, come_dict, come_lista, data
from cer.osservazione.analisi import ORE_FASCIA, ORE_GIORNO, Analisi
from cer.osservazione.meteo import forma

log = logging.getLogger("campana")

TARATURA_MIN, TARATURA_MAX = 0.4, 1.2
CONDIVISA_MINIMA_PER_TARARE_KWH = 1   # sotto questa stima non c'è abbastanza energia per tarare
COSTO_MINIMO_PER_RAPPORTO_EUR = 1.0   # nel valore per euro un costo sotto 1 € conta come 1 €
TOLLERANZA = 1e-9


def _mesi_fra(dal: date, al: date) -> list[tuple[int, int]]:
    """[(giorni, giorno dell'anno di metà periodo)] per ogni mese (o pezzo di mese) fra dal e al compresi."""
    periodi, inizio = [], dal
    while inizio <= al:
        fine_mese = inizio.replace(day=calendar.monthrange(inizio.year, inizio.month)[1])
        fine = min(al, fine_mese)
        giorni = (fine - inizio).days + 1
        meta = inizio + timedelta(days=giorni // 2)
        periodi.append((giorni, meta.timetuple().tm_yday))
        inizio = fine + timedelta(days=1)
    return periodi


class Campana:
    """L'energia che la comunità condivide da qui a fine partita.
    immissione, prelievo: kWh medi per ora del giorno (24 valori), l'immissione col sole di riferimento;
    mesi: [(giorni, fattore solare)] per ogni mese rimasto, col fattore che riporta l'immissione al sole del mese;
    taratura: correzione dal minimo dei profili medi al condiviso orario vero."""

    def __init__(self, immissione: list[float], prelievo: list[float], mesi: list[tuple[int, float]],
                 taratura: float = 1.0):
        self.immissione = list(immissione)
        self.prelievo = list(prelievo)
        self.mesi = list(mesi)
        self.taratura = taratura

    def copia(self) -> Campana:
        return Campana(self.immissione, self.prelievo, self.mesi, self.taratura)

    def _condivisa(self, immissione_in_piu: list[float] | None = None,
                   prelievo_in_piu: list[float] | None = None) -> float:
        """kWh condivisi fino a fine partita, con l'energia in più (kWh per ora del giorno) di chi entrasse."""
        totale = 0.0
        for giorni, fattore_solare in self.mesi:
            condivisa_giorno = 0.0
            for ora in range(ORE_GIORNO):
                immessa_in_piu = immissione_in_piu[ora] if immissione_in_piu else 0.0
                prelevata_in_piu = prelievo_in_piu[ora] if prelievo_in_piu else 0.0
                immessa = (self.immissione[ora] + immessa_in_piu) * fattore_solare
                prelevata = self.prelievo[ora] + prelevata_in_piu
                condivisa_giorno += immessa if immessa < prelevata else prelevata
            totale += giorni * condivisa_giorno
        return totale * self.taratura

    def valore(self) -> float:
        """kWh condivisi fino a fine partita dalla comunità com'è."""
        return self._condivisa()

    def delta(self, immissione_oraria: list[float], prelievo_orario: list[float],
              valore_attuale: float | None = None) -> float:
        """kWh condivisi in più fino a fine partita se entra chi immette e preleva i kWh dati (per ora del giorno).
        valore_attuale: il valore() di adesso, se chi chiama lo ha già calcolato."""
        prima = self.valore() if valore_attuale is None else valore_attuale
        return self._condivisa(immissione_oraria, prelievo_orario) - prima

    def aggiungi(self, immissione_oraria: list[float], prelievo_orario: list[float], peso: float = 1.0) -> None:
        """Fa entrare nella comunità chi immette e preleva i kWh dati, pesato (per esempio con la probabilità
        che accetti)."""
        self.immissione = [nostra + peso * sua for nostra, sua in zip(self.immissione, immissione_oraria)]
        self.prelievo = [nostro + peso * suo for nostro, suo in zip(self.prelievo, prelievo_orario)]

    def deficit(self) -> dict:
        """kWh mancanti fino a fine partita: immissione scoperta (prelievo in eccesso) e prelievo scoperto."""
        manca_immissione = manca_prelievo = 0.0
        for giorni, fattore_solare in self.mesi:
            for ora in range(ORE_GIORNO):
                immessa, prelevata = self.immissione[ora] * fattore_solare, self.prelievo[ora]
                manca_immissione += giorni * max(0.0, prelevata - immessa)
                manca_prelievo += giorni * max(0.0, immessa - prelevata)
        return {"immissione": round(manca_immissione), "prelievo": round(manca_prelievo)}


def _serie_della_comunita(analisi: Analisi) -> tuple[list[float], list[float]] | None:
    """(immissione, prelievo) della comunità per ogni ora del turno osservato: la somma delle serie orarie dei
    membri. None se nessun membro ha una serie."""
    profili = [profilo for profilo in analisi.profili.values() if profilo.serie_oraria]
    if not profili:
        return None
    ore = max(len(profilo.serie_oraria) for profilo in profili)
    immissione, prelievo = [0.0] * ore, [0.0] * ore
    for profilo in profili:
        for ora, (immessa, prelevata) in enumerate(profilo.serie_oraria[:ore]):
            immissione[ora] += immessa
            prelievo[ora] += prelevata
    return immissione, prelievo


def _giorno_medio(serie: list[float]) -> list[float]:
    """Media per ora del giorno (24 valori) di una serie oraria che parte dall'ora 0."""
    somma, quante = [0.0] * ORE_GIORNO, [0] * ORE_GIORNO
    for ora, kwh in enumerate(serie):
        somma[ora % ORE_GIORNO] += kwh
        quante[ora % ORE_GIORNO] += 1
    return [kwh / n if n else 0.0 for kwh, n in zip(somma, quante)]


def _ultimo_giorno_di_partita(ctx: dict | None, fine_turno: date) -> date:
    """L'ultimo giorno del calendario della partita; se manca (o è già passato) il 31 dicembre."""
    calendario = [turno for turno in come_lista(come_dict(come_dict(ctx).get("match_start")).get("calendar"))
                  if isinstance(turno, dict)]
    if calendario:
        ultimo = data(calendario[-1].get("to"))
        if ultimo and ultimo >= fine_turno:
            return ultimo
    return date(fine_turno.year, 12, 31)


def da_analisi(analisi: Analisi, obs: dict, ctx: dict | None) -> Campana | None:
    """Campana della comunità attuale, dal turno osservato fino all'ultimo giorno della partita. None se mancano
    i dati per costruirla (serie orarie, date del turno) o se la partita è finita."""
    serie = _serie_della_comunita(analisi)
    if serie is None:
        return None
    immissione, prelievo = serie
    giorni_osservati = len(immissione) / ORE_GIORNO
    if giorni_osservati < 1:
        return None
    immissione_media, prelievo_medio = _giorno_medio(immissione), _giorno_medio(prelievo)
    condivisa_vera = sum(min(immessa, prelevata) for immessa, prelevata in zip(immissione, prelievo))
    condivisa_dalle_medie = giorni_osservati * sum(
        min(immessa, prelevata) for immessa, prelevata in zip(immissione_media, prelievo_medio))
    taratura = 1.0
    if condivisa_dalle_medie > CONDIVISA_MINIMA_PER_TARARE_KWH:
        taratura = min(TARATURA_MAX, max(TARATURA_MIN, condivisa_vera / condivisa_dalle_medie))

    fine_turno = data(obs.get("tick_end"))
    if fine_turno is None:
        return None
    fine_partita = _ultimo_giorno_di_partita(ctx, fine_turno)
    # sole di riferimento: metà del turno osservato (quello prima di tick_start)
    inizio_turno = data(obs.get("tick_start")) or fine_turno
    meta_turno_osservato = inizio_turno - timedelta(days=max(1, int(giorni_osservati / 2)))
    sole_di_riferimento = forma(meta_turno_osservato.timetuple().tm_yday)
    domani = fine_turno + timedelta(days=1)
    if domani > fine_partita:
        return None
    mesi = [(giorni, forma(giorno_dell_anno) / sole_di_riferimento)
            for giorni, giorno_dell_anno in _mesi_fra(domani, fine_partita)]
    if not mesi:
        return None
    return Campana(immissione_media, prelievo_medio, mesi, taratura)


def orario(per_fascia: list[float], giorni: float) -> list[float]:
    """kWh per fascia nel turno → kWh per ora del giorno (uniformi dentro la fascia)."""
    if len(per_fascia) < FASCE:
        return [0.0] * ORE_GIORNO
    giorni = max(giorni, 1.0)
    return [per_fascia[ora // ORE_FASCIA] / (giorni * ORE_FASCIA) for ora in range(ORE_GIORNO)]


@dataclass
class Voce:
    """Un candidato a cui si può fare un'offerta, visto dalla campana."""
    immissione_oraria: list[float]   # kWh per ora del giorno che porterebbe
    prelievo_orario: list[float]
    p_accetta: float                 # probabilità che accetti
    costo: float                     # € attesi dell'offerta
    peso: float = 1.0                # moltiplica il valore (1 = pieno)


def scegli_greedy(campana: Campana, voci: dict[str, Voce], budget: float, max_n: int) -> list[str]:
    """Gli id scelti con un greedy sul guadagno marginale della campana: rivaluta i candidati toccati dall'ultimo
    aggiunto (inclusi quelli con ΔC iniziale nullo) quando la complementarità può alzarne il valore. Due ordini
    (guadagno, guadagno per euro); vince quello con più valore."""
    mesi = tuple(campana.mesi)
    taratura = campana.taratura
    ore_v = {cid: tuple(h for h in range(ORE_GIORNO) if v.immissione_oraria[h] or v.prelievo_orario[h])
             for cid, v in voci.items()}
    mask_v = {cid: sum(1 << h for h in ore) for cid, ore in ore_v.items()}
    peso_v = {cid: v.p_accetta * v.peso * taratura for cid, v in voci.items()}

    def val_ora(ih: float, ph: float) -> float:
        tot = 0.0
        for giorni, s in mesi:
            is_ = ih * s
            tot += giorni * (is_ if is_ < ph else ph)
        return tot

    def scegli_in_ordine(per_euro: bool) -> tuple[list[str], float]:
        imm, pre = list(campana.immissione), list(campana.prelievo)
        h_val = [val_ora(imm[h], pre[h]) for h in range(ORE_GIORNO)]
        rimasti = set(voci)
        cache: dict[str, float] = {}
        scelti, spesa, totale = [], 0.0, 0.0
        mask_sporco = (1 << ORE_GIORNO) - 1
        while rimasti and len(scelti) < max_n:
            migliore, best_score, best_g = None, 0.0, 0.0
            for cid in list(rimasti):
                v = voci[cid]
                if spesa + v.costo > budget + TOLLERANZA:
                    rimasti.discard(cid)
                    continue
                if cid not in cache or (mask_v[cid] & mask_sporco):
                    di, dp = v.immissione_oraria, v.prelievo_orario
                    d_raw = 0.0
                    for h in ore_v[cid]:
                        d_raw += val_ora(imm[h] + di[h], pre[h] + dp[h]) - h_val[h]
                    cache[cid] = peso_v[cid] * d_raw
                kwh = cache[cid]
                punti = kwh / max(v.costo, COSTO_MINIMO_PER_RAPPORTO_EUR) if per_euro else kwh
                if kwh > 0 and (migliore is None or punti > best_score or (punti == best_score and cid < migliore)):
                    migliore, best_score, best_g = cid, punti, kwh
            if migliore is None:
                break
            v = voci[migliore]
            rimasti.discard(migliore)
            scelti.append(migliore)
            spesa += v.costo
            totale += best_g
            di, dp, p = v.immissione_oraria, v.prelievo_orario, v.p_accetta
            for h in ore_v[migliore]:
                imm[h] += p * di[h]
                pre[h] += p * dp[h]
                h_val[h] = val_ora(imm[h], pre[h])
            mask_sporco = mask_v[migliore]
        return scelti, totale

    per_guadagno, per_guadagno_al_costo = scegli_in_ordine(False), scegli_in_ordine(True)
    return (per_guadagno if per_guadagno[1] >= per_guadagno_al_costo[1] else per_guadagno_al_costo)[0]
