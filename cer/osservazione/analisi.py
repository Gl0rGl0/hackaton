"""Pulizia delle serie dei membri e conti per fascia. Solo numeri: nessun testo libero viene letto qui.

Le serie `last_tick_kwh` sono sporche (misurato sulla prova del 19/12): -9999, 'NaN', 'n/d', virgole
decimali ('5,51'), ore duplicate, valori in Wh invece di kWh (x1000), flag di qualità non affidabili.
"""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field

from cer.comuni import FASCE, come_dict, come_lista, numero

ORE_FASCIA = 24 // FASCE
TARIFFA_DEFAULT = 0.20  # €/kWh condiviso, misurata sulla prova
TARIFFA_MIN, TARIFFA_MAX = 0.08, 0.30

# tetti di plausibilità per i dati dichiarati dai candidati (le dichiarazioni sono gonfiate o sbagliate)
KWP_MAX_TIPO = {
    "famiglia_consumatrice": 0.0, "pmi_consumatrice": 0.0,
    "famiglia_prosumer": 20.0, "pmi_prosumer": 200.0,
    "piccola_industria": 1000.0, "produttore_immissione_totale": 1000.0,
}
CONSUMO_MAX_TIPO = {
    "famiglia_consumatrice": 12_000.0, "famiglia_prosumer": 12_000.0,
    "pmi_consumatrice": 300_000.0, "pmi_prosumer": 300_000.0,
    "piccola_industria": 3_000_000.0, "produttore_immissione_totale": 50_000.0,
}
# prelievo orario massimo plausibile per tipo (kWh in un'ora)
PRE_ORARIO_MAX = {
    "famiglia_consumatrice": 8.0, "famiglia_prosumer": 8.0,
    "pmi_consumatrice": 150.0, "pmi_prosumer": 150.0,
    "piccola_industria": 2500.0, "produttore_immissione_totale": 10.0,
}
PRODUTTORI = ("famiglia_prosumer", "pmi_prosumer", "piccola_industria", "produttore_immissione_totale")


def valore(x) -> float | None:
    """Numero pulito o None: accetta '5,51', scarta NaN, 'n/d', negativi e sentinelle."""
    if isinstance(x, bool) or x is None:
        return None
    if isinstance(x, str):
        try:
            x = float(x.strip().replace(",", "."))
        except ValueError:
            return None
    if not isinstance(x, (int, float)):
        return None
    v = float(x)
    if not math.isfinite(v) or v < 0:
        return None
    return v


@dataclass
class Profilo:
    """kWh medi per ora, per fascia, di un membro nel turno precedente."""
    immissione: list[float]
    prelievo: list[float]
    serie_oraria: list[tuple[float, float]] = field(default_factory=list)  # ricostruita: (immissione, prelievo)
    affidabile: bool = True


def _pulisci_canale(righe: list[tuple[int, float]], tetto: float) -> dict[int, float]:
    """Toglie i valori fuori scala: prova a leggerli come Wh (/1000), altrimenti li scarta."""
    if not righe:
        return {}
    positivi = sorted(v for _, v in righe if v > 0)
    mediana = positivi[len(positivi) // 2] if positivi else 0.0
    if tetto > 0 and mediana > tetto:  # serie intera in Wh
        righe = [(h, v / 1000) for h, v in righe]
        mediana /= 1000
    soglia = max(15 * mediana, 1.0)
    soglia = min(soglia, tetto) if tetto > 0 else soglia
    out = {}
    for h, v in righe:
        if v > soglia:
            v = v / 1000 if v / 1000 <= soglia else None
        if v is not None and h not in out:
            out[h] = v
    return out


def profilo_membro(m: dict) -> Profilo | None:
    s = come_dict(m.get("last_tick_kwh"))
    ore = int(numero(s.get("ore"), 0, 24 * 400))
    if ore <= 0:
        return None
    inizio = str(s.get("inizio") or "")
    ora0 = int(inizio[11:13]) if len(inizio) >= 13 and inizio[11:13].isdigit() else 0
    kwp = numero(m.get("kwp"), 0, 5000)
    imm_r, pre_r, viste = [], [], set()
    for r in come_lista(s.get("serie")):
        if not isinstance(r, list) or len(r) < 3 or isinstance(r[0], bool) or not isinstance(r[0], int):
            continue
        h = r[0]
        if not 0 <= h < ore or h in viste:
            continue
        i, p = valore(r[1]), valore(r[2])
        if i is None and p is None:
            continue
        viste.add(h)
        if i is not None:
            imm_r.append((h, i))
        if p is not None:
            pre_r.append((h, p))
    tetto_imm = kwp * 1.1 if kwp > 0 else 0.5  # senza impianto può immettere solo da batteria
    tetto_imm += numero(m.get("battery_kwh"), 0, 5000) * 0.6
    imm = _pulisci_canale(imm_r, tetto_imm)
    pre = _pulisci_canale(pre_r, PRE_ORARIO_MAX.get(str(m.get("type")), 2500.0))
    if len(viste) < 0.3 * ore:
        return None

    # media per ora del giorno, per riempire le ore mancanti
    def medie(d: dict[int, float]) -> list[float]:
        acc = [[] for _ in range(24)]
        for h, v in d.items():
            acc[(ora0 + h) % 24].append(v)
        tutte = list(d.values())
        base = statistics.fmean(tutte) if tutte else 0.0
        return [statistics.fmean(a) if a else base for a in acc]

    mi, mp = medie(imm), medie(pre)
    serie = []
    for h in range(ore):
        hd = (ora0 + h) % 24
        serie.append((imm.get(h, mi[hd]), pre.get(h, mp[hd])))
    fi = [sum(mi[f * ORE_FASCIA:(f + 1) * ORE_FASCIA]) / ORE_FASCIA for f in range(FASCE)]
    fp = [sum(mp[f * ORE_FASCIA:(f + 1) * ORE_FASCIA]) / ORE_FASCIA for f in range(FASCE)]
    return Profilo(fi, fp, serie, len(viste) >= 0.7 * ore)


@dataclass
class Analisi:
    tick: int
    turni_rimasti: int
    giorni: float
    tariffa: float
    membri: list[dict]
    profili: dict[str, Profilo]
    # aggregati per fascia nel turno precedente, kWh totali
    immessa_per_fascia: list[float]
    prelevata_per_fascia: list[float]
    condivisa_per_fascia: list[float]
    # valore marginale: frazione condivisa di un kWh in più immesso / prelevato, per fascia
    marginale_immissione: list[float]
    marginale_prelievo: list[float]
    rapporto_solare: float
    ore_osservate: int
    kwh_per_kwp_giorno: list[float]  # immissione per kWp per giorno, per fascia, dei nostri produttori
    spazio_immissione: list[float]   # kWh per fascia che un nuovo produttore potrebbe ancora condividere (prelievo scoperto)
    spazio_prelievo: list[float]     # kWh per fascia che un nuovo consumatore potrebbe ancora condividere (immissione in eccesso)


def tariffa_stimata(obs: dict) -> float:
    ytd = come_dict(come_dict(obs.get("cer")).get("year_to_date"))
    inc, cond = numero(ytd.get("incentivo_maturato")), numero(ytd.get("energia_condivisa_kwh"))
    estratti = [e for e in come_lista(come_dict(obs.get("cer")).get("estratti_mensili")) if isinstance(e, dict)]
    if estratti:  # il mese più recente pesa di più: la tariffa segue il prezzo
        tot = come_dict(estratti[-1].get("cer_totali"))
        i2, c2 = numero(tot.get("incentivo_maturato_eur")), numero(tot.get("condivisa_kwh"))
        if c2 > 200:
            return numero(i2 / c2, TARIFFA_MIN, TARIFFA_MAX)
    if cond > 200:
        return numero(inc / cond, TARIFFA_MIN, TARIFFA_MAX)
    return TARIFFA_DEFAULT


def somma_solare(obs: dict) -> float:
    tot = 0.0
    for giorno in come_lista(come_dict(obs.get("forecast")).get("indice_solare")):
        for v in come_lista(giorno):
            x = valore(v)
            if x is not None and x <= 2:
                tot += x
    return tot


def analizza(obs: dict, solare_precedente: float | None = None, ctx: dict | None = None) -> Analisi:
    cer = come_dict(obs.get("cer"))
    membri = [m for m in come_lista(cer.get("members")) if isinstance(m, dict) and isinstance(m.get("id"), str)]
    profili = {}
    for m in membri:
        p = profilo_membro(m)
        if p is not None:
            profili[m["id"]] = p

    n_ore = max((len(p.serie_oraria) for p in profili.values()), default=0)
    imm_h, pre_h = [0.0] * n_ore, [0.0] * n_ore
    for p in profili.values():
        for h, (i, q) in enumerate(p.serie_oraria[:n_ore]):
            imm_h[h] += i
            pre_h[h] += q

    imm_f, pre_f, cond_f = [0.0] * FASCE, [0.0] * FASCE, [0.0] * FASCE
    imm_cond, pre_cond = [0.0] * FASCE, [0.0] * FASCE
    imm_w, pre_w = [0.0] * FASCE, [0.0] * FASCE
    spazio_imm, spazio_pre = [0.0] * FASCE, [0.0] * FASCE
    for h in range(n_ore):
        f = (h % 24) // ORE_FASCIA
        i, q = imm_h[h], pre_h[h]
        imm_f[f] += i
        pre_f[f] += q
        cond_f[f] += min(i, q)
        spazio_imm[f] += max(0.0, q - i)
        spazio_pre[f] += max(0.0, i - q)
        # pesi: il profilo attuale più un minimo, così anche le ore quasi vuote contano
        imm_w[f] += i + 0.01
        pre_w[f] += q + 0.01
        if i < q:   # un kWh immesso in più qui sarebbe condiviso
            imm_cond[f] += i + 0.01
        if i > q:   # un kWh prelevato in più qui sarebbe condiviso
            pre_cond[f] += q + 0.01
    m_imm = [imm_cond[f] / imm_w[f] if imm_w[f] > 0 else 1.0 for f in range(FASCE)]
    m_pre = [pre_cond[f] / pre_w[f] if pre_w[f] > 0 else 0.0 for f in range(FASCE)]

    # produzione per kWp dei nostri impianti, per stimare i candidati
    kwp_tot = sum(numero(m.get("kwp"), 0, KWP_MAX_TIPO.get(str(m.get("type")), 1000))
                  for m in membri if m["id"] in profili)
    giorni = max(n_ore / 24, 1.0)
    if kwp_tot > 5:
        per_kwp = [sum(p.immissione[f] for mid, p in profili.items()) * ORE_FASCIA / kwp_tot for f in range(FASCE)]
    else:
        per_kwp = [0.0, 0.0, 1.2, 1.4, 0.4, 0.0]  # kWh/kWp/giorno, valori prudenti di riserva

    solare = somma_solare(obs)
    rapporto = 1.0
    if solare_precedente and solare_precedente > 1 and solare > 0:
        rapporto = numero(solare / solare_precedente, 0.5, 2.0)

    tick = int(numero(obs.get("tick")))
    n_ticks = int(numero(obs.get("n_ticks"), 1, 1000, 15))
    giorni_turno = numero(come_dict(obs.get("forecast")).get("giorni"), 1, 60, 25)
    return Analisi(
        tick=tick, turni_rimasti=max(n_ticks - tick, 1), giorni=giorni_turno,
        tariffa=tariffa_stimata(obs), membri=membri, profili=profili,
        immessa_per_fascia=imm_f, prelevata_per_fascia=pre_f, condivisa_per_fascia=cond_f, marginale_immissione=m_imm, marginale_prelievo=m_pre,
        rapporto_solare=rapporto, ore_osservate=n_ore, kwh_per_kwp_giorno=per_kwp,
        # senza serie (primo turno) lo spazio è ignoto: nessun limite
        spazio_immissione=[x * giorni_turno * 24 / n_ore for x in spazio_imm] if n_ore else [1e6] * FASCE,
        spazio_prelievo=[x * giorni_turno * 24 / n_ore * rapporto for x in spazio_pre] if n_ore else [0.0] * FASCE,
    )


def kwh_turno(p: Profilo, giorni: float, solare: float = 1.0) -> tuple[list[float], list[float]]:
    """kWh attesi nel prossimo turno per fascia (immissione scalata col sole previsto)."""
    k = ORE_FASCIA * giorni
    return [x * k * solare for x in p.immissione], [x * k for x in p.prelievo]
