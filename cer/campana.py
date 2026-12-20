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
import heapq
import logging
from datetime import date, timedelta

from cer.comuni import FASCE, come_dict, come_lista, data
from cer.osservazione.analisi import ORE_FASCIA
from cer.osservazione.meteo import forma

log = logging.getLogger("campana")
ORE = 24


def _segmenti(dal: date, al: date) -> list[tuple[int, float]]:
    """[(giorni, giorno dell'anno di metà segmento)] per ogni mese fra dal e al compresi."""
    out, d = [], dal
    while d <= al:
        fine = min(al, d.replace(day=calendar.monthrange(d.year, d.month)[1]))
        giorni = (fine - d).days + 1
        meta = d + timedelta(days=giorni // 2)
        out.append((giorni, meta.timetuple().tm_yday))
        d = fine + timedelta(days=1)
    return out


class Campana:
    """mesi: [(giorni, fattore solare)]; imm24/pre24: kWh medi per ora del giorno (sole di riferimento)."""

    def __init__(self, imm24: list[float], pre24: list[float], mesi: list[tuple[int, float]], taratura: float = 1.0):
        self.imm = list(imm24)
        self.pre = list(pre24)
        self.mesi = list(mesi)
        self.taratura = taratura

    def copia(self) -> Campana:
        return Campana(self.imm, self.pre, self.mesi, self.taratura)

    def _c(self, di=None, dp=None) -> float:
        tot = 0.0
        for giorni, s in self.mesi:
            g = 0.0
            for h in range(ORE):
                i = (self.imm[h] + (di[h] if di else 0.0)) * s
                p = self.pre[h] + (dp[h] if dp else 0.0)
                g += i if i < p else p
            tot += giorni * g
        return tot * self.taratura

    def valore(self) -> float:
        return self._c()

    def delta(self, di: list[float], dp: list[float], base: float | None = None) -> float:
        """kWh condivisi in più fino a fine partita se entra chi immette di e preleva dp (kWh/ora del giorno)."""
        return self._c(di, dp) - (self.valore() if base is None else base)

    def aggiungi(self, di: list[float], dp: list[float], peso: float = 1.0) -> None:
        self.imm = [a + peso * b for a, b in zip(self.imm, di)]
        self.pre = [a + peso * b for a, b in zip(self.pre, dp)]

    def deficit(self) -> dict:
        """kWh mancanti fino a fine partita: immissione scoperta (prelievo in eccesso) e prelievo scoperto."""
        manca_imm = manca_pre = 0.0
        for giorni, s in self.mesi:
            for h in range(ORE):
                i, p = self.imm[h] * s, self.pre[h]
                manca_imm += giorni * max(0.0, p - i)
                manca_pre += giorni * max(0.0, i - p)
        return {"immissione": round(manca_imm), "prelievo": round(manca_pre)}


def da_analisi(a, obs: dict, ctx: dict | None) -> Campana | None:
    """Campana della comunità attuale, dal turno osservato fino all'ultimo giorno della partita."""
    profili = [p for p in a.profili.values() if p.serie_oraria]
    if not profili:
        return None
    n_ore = max(len(p.serie_oraria) for p in profili)
    imm_h, pre_h = [0.0] * n_ore, [0.0] * n_ore
    for p in profili:
        for h, (i, q) in enumerate(p.serie_oraria[:n_ore]):
            imm_h[h] += i
            pre_h[h] += q
    giorni_oss = n_ore / ORE
    if giorni_oss < 1:
        return None
    imm24, pre24, conta = [0.0] * ORE, [0.0] * ORE, [0] * ORE
    for h in range(n_ore):
        imm24[h % ORE] += imm_h[h]
        pre24[h % ORE] += pre_h[h]
        conta[h % ORE] += 1
    imm24 = [x / c if c else 0.0 for x, c in zip(imm24, conta)]
    pre24 = [x / c if c else 0.0 for x, c in zip(pre24, conta)]
    vero = sum(min(i, q) for i, q in zip(imm_h, pre_h))
    stimato = giorni_oss * sum(min(i, q) for i, q in zip(imm24, pre24))
    taratura = min(1.2, max(0.4, vero / stimato)) if stimato > 1 else 1.0

    fine_turno = data(obs.get("tick_end"))
    if fine_turno is None:
        return None
    fine = date(fine_turno.year, 12, 31)
    cal = [c for c in come_lista(come_dict(come_dict(ctx).get("match_start")).get("calendar")) if isinstance(c, dict)]
    if cal:
        ultimo = data(cal[-1].get("to"))
        if ultimo and ultimo >= fine_turno:
            fine = ultimo
    # sole di riferimento: metà del turno osservato (quello prima di tick_start)
    inizio = data(obs.get("tick_start")) or fine_turno
    rif = forma((inizio - timedelta(days=max(1, int(giorni_oss / 2)))).timetuple().tm_yday)
    dal = fine_turno + timedelta(days=1)
    mesi = [(g, forma(doy) / rif) for g, doy in _segmenti(dal, fine)] if dal <= fine else []
    if not mesi:
        return None
    return Campana(imm24, pre24, mesi, taratura)


def orario(per_fascia: list[float], giorni: float) -> list[float]:
    """kWh per fascia nel turno → kWh per ora del giorno (uniformi dentro la fascia)."""
    g = max(giorni, 1.0)
    return [per_fascia[h // ORE_FASCIA] / (g * ORE_FASCIA) for h in range(ORE)] if len(per_fascia) >= FASCE else [0.0] * ORE


def scegli_greedy(camp: Campana, voci: dict, budget: float, max_n: int) -> list[str]:
    """Greedy pigro sul guadagno marginale della campana (la funzione è concava: i guadagni scendono soltanto).
    voci[id] = {"di", "dp", "p", "costo", "peso"}: valore = p × peso × ΔC. Due ordini (valore, valore per euro),
    vince quello con più valore, come lo zaino della manche 1."""
    def corri(per_euro: bool) -> tuple[list[str], float]:
        c = camp.copia()
        base = c.valore()
        coda = []
        for cid, v in voci.items():
            g = v["p"] * v["peso"] * c.delta(v["di"], v["dp"], base)
            if g > 0:
                heapq.heappush(coda, (-(g / max(v["costo"], 1.0) if per_euro else g), cid, g))
        scelti, spesa, totale = [], 0.0, 0.0
        while coda and len(scelti) < max_n:
            _neg, cid, _g = heapq.heappop(coda)
            v = voci[cid]
            if spesa + v["costo"] > budget + 1e-9:
                continue
            g = v["p"] * v["peso"] * c.delta(v["di"], v["dp"], base)   # guadagno con la comunità di adesso
            score = g / max(v["costo"], 1.0) if per_euro else g
            if coda and score < -coda[0][0] - 1e-9:
                if g > 0:
                    heapq.heappush(coda, (-score, cid, g))
                continue
            if g <= 0:
                continue
            scelti.append(cid)
            spesa += v["costo"]
            totale += g
            c.aggiungi(v["di"], v["dp"], v["p"])
            base = c.valore()
        return scelti, totale
    a, b = corri(False), corri(True)
    return (a if a[1] >= b[1] else b)[0]
