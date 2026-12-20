"""Conto di cassa a ciclo chiuso sulle partite registrate (pacchetto F del piano manche 2).

(a) `ricostruisci(cartella)`: rifà la cassa registrata al centesimo con
        cassa[t+1] = cassa[t] + Σ movimenti[t+1] (tranne "sociale" e "capitale") − sociale deciso[t]
    ("sociale" nei movimenti del turno dopo è il versamento deciso al turno prima, "capitale" è già nella cassa
    del turno 0).

(b) `simula(partita, decisioni, cfg, scenario)`: ricalcola premi, sociale, rate dei bonus, permanenza, interessi e
    cassa per turno con decisioni diverse, tenendo fissi ingressi, uscite e incentivo veri. Le voci che non
    dipendono dalle decisioni (acconto, gestione, quote d'ingresso) restano quelle registrate; quelle che
    dipendono si correggono per differenza rispetto al giocato, così con le decisioni giocate la cassa simulata
    coincide con quella vera. `ciclo_chiuso(...)` chiude il giro: a ogni turno l'osservazione riceve la cassa
    simulata (e listino, permanenza, sociale dell'anno coerenti con le decisioni nuove) prima della strategia.

Modello dei premi (misurato sulla manche 1): premio del mese = Σ membri Σ fasce listino[categoria][canale][fascia] ×
kWh del canale (immissione e prelievo interi, non solo la parte condivisa), col listino in vigore in ogni ora.
kWh orari dalle serie `last_tick_kwh` (turno p dall'osservazione p+1), ripulite (virgole, duplicati, Wh, ore
mancanti riempite col profilo orario del membro) e tarate mese per mese sui totali ufficiali della CER
(`estratti_mensili[].cer_totali.immessa_kwh / prelevata_kwh`). Manche 1: errore mensile entro ±2,2%.

Approssimazioni:
- I kWh dei membri non cambiano col listino (spostamenti dei consumi non modellati), quindi nemmeno condivisa e
  incentivo: acconto e conguaglio restano quelli veri. Le uscite che un listino diverso provocherebbe non ci sono.
- Ingressi e uscite restano quelli veri. Chi è entrato prende il bonus della decisione nuova se questa gli fa
  un'offerta, altrimenti quello vero (prudente). Offerte nuove a chi non è entrato: costo zero, salvo lo scenario
  "tutte le offerte accettate" (bonus, quota, gestione, permanenza e premio medio del tipo; incentivo in più: zero).
- Bonus in tre rate ai saldi del mese d'ingresso e dei due successivi; le rate continuano dopo un'uscita.
- Permanenza: membri per categoria dell'osservazione col saldo × tariffa (entra solo come differenza di tariffa).
- Interessi: `INTERESSE_MESE` sul debito dopo il saldo, solo per la differenza fra debito simulato e vero.
- Saldi dopo l'ultima decisione (dicembre, o i mesi di una partita interrotta): stimati. Incentivo dal cumulato
  `year_to_date.incentivo_maturato`, esteso alle ore non osservate col ritmo dell'ultimo turno; premi col modello
  più le ore non osservate al ritmo dell'ultimo periodo e al listino dell'ultima decisione; gestione e
  permanenza sui membri finali; rate dei bonus ancora dovute. Niente quote e bonus di chi entra dopo l'ultima
  osservazione. Il conguaglio (20% dell'incentivo) arriva dopo: riportato a parte.

Nessun numero di scenario: date, turni, fido e limiti dalle registrazioni e da config.
"""
from __future__ import annotations

import json
import math
import statistics
import time
from array import array
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path

from cer import config
from cer.comuni import CATEGORIE, FASCE, come_dict, come_lista
from cer.percorsi import REGISTRAZIONI

ORE_FASCIA = 24 // FASCE
VOCI_FUORI_SALDO = ("sociale", "capitale", "interesse")


def _num(x, default: float = 0.0) -> float:
    if isinstance(x, bool) or x is None:
        return default
    try:
        v = float(x)
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) else default


def _valore(x) -> float | None:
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
    return v if math.isfinite(v) and v >= 0 else None


def _dt(s) -> datetime | None:
    try:
        return datetime.fromisoformat(str(s)[:16])
    except (TypeError, ValueError):
        return None


def _pulisci(d: dict) -> dict:
    """Valori fuori scala rispetto alla mediana del canale: letti come Wh (/1000) o scartati."""
    pos = sorted(v for v in d.values() if v > 0)
    if not pos:
        return d
    soglia = max(20 * pos[len(pos) // 2], 1.0)
    out = {}
    for h, v in d.items():
        if v > soglia:
            v = v / 1000 if v / 1000 <= soglia else None
        if v is not None:
            out[h] = v
    return out


def _serie_oraria(m: dict, inizio_default):
    lt = come_dict(m.get("last_tick_kwh"))
    ini = _dt(lt.get("inizio")) or inizio_default
    ore = int(_num(lt.get("ore")))
    if ini is None or ore <= 0 or ore > 24 * 400:
        return None
    imm, pre = {}, {}
    for r in come_lista(lt.get("serie")):
        if not isinstance(r, list) or len(r) < 3 or isinstance(r[0], bool) or not isinstance(r[0], int):
            continue
        h = r[0]
        if not 0 <= h < ore:
            continue
        i, p = _valore(r[1]), _valore(r[2])
        if i is not None and h not in imm:
            imm[h] = i
        if p is not None and h not in pre:
            pre[h] = p
    out = []
    for canale in (_pulisci(imm), _pulisci(pre)):
        acc = [[] for _ in range(24)]
        for h, v in canale.items():
            acc[(ini.hour + h) % 24].append(v)
        media = [statistics.fmean(a) if a else 0.0 for a in acc]
        out.append(array("d", (canale.get(h, media[(ini.hour + h) % 24]) for h in range(ore))))
    return ini, out[0], out[1]


@dataclass
class Turno:
    """Riassunto di un'osservazione (nota, avvisi e motivo non si leggono)."""
    tick: int
    inizio: datetime | None
    fine: datetime | None
    cassa: int
    debito: int
    movimenti: dict
    entrati: list
    membri: dict
    estratti: dict
    ytd: dict
    candidati: dict
    fido: float


@dataclass
class Periodo:
    tick: int
    inizio: datetime
    ore: int
    fasce: dict = field(default_factory=dict)       # (mese0, categoria) -> (imm6, pre6)
    per_membro: dict = field(default_factory=dict)  # id -> {mese0: (categoria, tipo, imm6, pre6)}
    ore_mese: dict = field(default_factory=dict)
    imm_ora: array = field(default_factory=lambda: array("d"))
    pre_ora: array = field(default_factory=lambda: array("d"))
    imprese_ora: dict = field(default_factory=dict)


class Partita:
    def __init__(self, cartella):
        self.cartella = Path(cartella)
        ms = self.cartella / "match_start.json"
        self.match_start = json.loads(ms.read_text()) if ms.exists() else None
        self.file_turni = {int(f.stem.split("_")[1]): f for f in sorted(self.cartella.glob("tick_*.json"))}
        self.ticks = sorted(self.file_turni)
        self.decisioni_giocate, self.diari = {}, {}
        for t in self.ticks:
            f = self.cartella / f"decisione_{t:03d}.json"
            if f.exists():
                self.decisioni_giocate[t] = json.loads(f.read_text())
            f = self.cartella / f"diario_{t:03d}.json"
            if f.exists():
                self.diari[t] = json.loads(f.read_text())
        self.turni, self.periodi, self.listini_registrati = {}, {}, {}
        prec = None
        for t in self.ticks:
            obs = self.osservazione(t)
            self.turni[t] = self._riassumi(obs)
            if t - 1 in self.turni:
                self.listini_registrati[t - 1] = come_dict(come_dict(obs.get("cer")).get("listino"))
                self.periodi[t - 1] = self._periodo(obs, t - 1, prec)
            prec = self.turni[t].inizio
            del obs
        self.saldi = {}
        for t in self.ticks:
            for m in self.turni[t].estratti:
                self.saldi.setdefault(m, t)
        self._taratura()

    def osservazione(self, t: int) -> dict:
        return json.loads(self.file_turni[t].read_text())

    def _riassumi(self, obs: dict) -> Turno:
        cer = come_dict(obs.get("cer"))
        lt = come_dict(cer.get("last_tick"))
        estratti = {}
        for e in come_lista(cer.get("estratti_mensili")):
            e = come_dict(e)
            if isinstance(e.get("month"), int):
                estratti[e["month"]] = {k: _num(v) for k, v in come_dict(e.get("cer_totali")).items()}
        lim_ms = come_dict(come_dict(self.match_start).get("limits"))
        return Turno(
            tick=int(_num(obs.get("tick"))), inizio=_dt(obs.get("tick_start")), fine=_dt(obs.get("tick_end")),
            cassa=int(_num(cer.get("cash_cents"))), debito=int(_num(cer.get("debt_cents"))),
            movimenti={k: int(_num(v)) for k, v in come_dict(lt.get("movimenti_cents")).items()},
            entrati=[(e.get("id"), _num(e.get("bonus_eur"))) for e in come_lista(lt.get("entrati")) if isinstance(e, dict)],
            membri={m.get("id"): (m.get("category"), m.get("type")) for m in come_lista(cer.get("members"))
                    if isinstance(m, dict) and isinstance(m.get("id"), str)},
            estratti=estratti, ytd={k: _num(v) for k, v in come_dict(cer.get("year_to_date")).items()},
            candidati={c.get("id"): (c.get("category"), c.get("type"))
                       for c in come_lista(come_dict(obs.get("market")).get("candidates"))
                       if isinstance(c, dict) and isinstance(c.get("id"), str)},
            fido=_num(come_dict(obs.get("limits")).get("fido_eur"), _num(lim_ms.get("fido_eur"))))

    def _periodo(self, obs: dict, p: int, inizio_default) -> Periodo:
        per = None
        for m in come_lista(come_dict(obs.get("cer")).get("members")):
            if not isinstance(m, dict) or not isinstance(m.get("id"), str):
                continue
            s = _serie_oraria(m, inizio_default)
            if s is None:
                continue
            ini, imm, pre = s
            cat = m.get("category") if m.get("category") in CATEGORIE else "non_impresa"
            if per is None:
                per = Periodo(tick=p, inizio=ini, ore=len(imm), imm_ora=array("d", [0.0] * len(imm)),
                              pre_ora=array("d", [0.0] * len(imm)))
                for h in range(per.ore):
                    mm = (ini + timedelta(hours=h)).month - 1
                    per.ore_mese[mm] = per.ore_mese.get(mm, 0) + 1
            off = int((ini - per.inizio).total_seconds() // 3600)
            mesi: dict = {}
            for h in range(len(imm)):
                dt = ini + timedelta(hours=h)
                v = mesi.setdefault(dt.month - 1, ([0.0] * FASCE, [0.0] * FASCE))
                f = dt.hour // ORE_FASCIA
                v[0][f] += imm[h]
                v[1][f] += pre[h]
                hh = h + off
                if 0 <= hh < per.ore:
                    per.imm_ora[hh] += imm[h]
                    per.pre_ora[hh] += pre[h]
            for mm, (i6, p6) in mesi.items():
                tot = per.fasce.setdefault((mm, cat), ([0.0] * FASCE, [0.0] * FASCE))
                for f in range(FASCE):
                    tot[0][f] += i6[f]
                    tot[1][f] += p6[f]
                per.per_membro.setdefault(m["id"], {})[mm] = (cat, m.get("type"), i6, p6)
            if cat == "impresa" and off == 0 and len(imm) == per.ore:
                per.imprese_ora[m["id"]] = (imm, pre)
        return per or Periodo(tick=p, inizio=inizio_default or datetime(2000, 1, 1), ore=0)

    def _taratura(self) -> None:
        somme: dict = {}
        for per in self.periodi.values():
            for (mm, _c), (i6, p6) in per.fasce.items():
                s = somme.setdefault(mm, [0.0, 0.0])
                s[0] += sum(i6)
                s[1] += sum(p6)
        self.fattori = {}
        for mm, tick in self.saldi.items():
            tot = self.turni[tick].estratti[mm]
            s = somme.get(mm, [0.0, 0.0])
            fi = tot.get("immessa_kwh", 0.0) / s[0] if s[0] > 0 else 1.0
            fp = tot.get("prelevata_kwh", 0.0) / s[1] if s[1] > 0 else 1.0
            self.fattori[mm] = (min(max(fi, 0.5), 2.0), min(max(fp, 0.5), 2.0))
        self.fattore_tipico = ((statistics.median(f[0] for f in self.fattori.values()),
                                statistics.median(f[1] for f in self.fattori.values())) if self.fattori else (1.0, 1.0))

    def fattore(self, mm: int):
        return self.fattori.get(mm, self.fattore_tipico)

    @property
    def anno(self) -> int:
        t0 = self.turni[self.ticks[0]].inizio
        return t0.year if t0 else 2000

    def periodo_decisione(self, t: int):
        tu = self.turni[t]
        if t + 1 in self.turni and self.turni[t + 1].inizio:
            return tu.inizio, self.turni[t + 1].inizio
        return tu.inizio, (tu.fine + timedelta(hours=1)) if tu.fine else None


@lru_cache(maxsize=6)
def carica(cartella: str) -> Partita:
    return Partita(cartella)


def partita(x) -> Partita:
    return x if isinstance(x, Partita) else carica(str(Path(x).resolve()))


# ---------------------------------------------------------------- (a) ricostruzione

def ricostruisci(cartella) -> dict:
    """Cassa registrata contro cassa ricostruita, per turno (centesimi)."""
    P = partita(cartella)
    righe, cassa, soc_prec, max_diff = [], None, 0.0, 0
    for t in P.ticks:
        tu = P.turni[t]
        if cassa is None:
            cassa = tu.cassa
        else:
            cassa += sum(v for k, v in tu.movimenti.items() if k not in ("sociale", "capitale")) - round(soc_prec * 100)
        diff = tu.cassa - cassa
        max_diff = max(max_diff, abs(diff))
        righe.append({"tick": t, "cassa_registrata": tu.cassa, "cassa_ricostruita": cassa, "differenza": diff,
                      "sociale_versato_eur": -tu.movimenti.get("sociale", 0) / 100, "sociale_deciso_prima_eur": soc_prec})
        soc_prec = _num(come_dict(P.decisioni_giocate.get(t)).get("sociale_eur"))
    return {"righe": righe, "max_differenza_cent": max_diff, "turni": len(righe)}


# ---------------------------------------------------------------- (b) premi e simulazione

def _listino_di(dec, P: Partita, p: int) -> dict:
    if isinstance(dec, dict) and isinstance(dec.get("listino"), dict):
        return dec["listino"]
    if p in P.decisioni_giocate:
        return come_dict(P.decisioni_giocate[p].get("listino"))
    return P.listini_registrati.get(p, {})


def _prezzi(listino: dict, cat: str):
    c = come_dict(come_dict(listino).get(cat))
    return ([_num(x) for x in (come_lista(c.get("immissione")) + [0.0] * FASCE)[:FASCE]],
            [_num(x) for x in (come_lista(c.get("prelievo")) + [0.0] * FASCE)[:FASCE]])


def premi_periodo_mese(P: Partita, p: int, listino: dict, escludi=frozenset()) -> dict:
    per = P.periodi.get(p)
    if per is None:
        return {}
    out: dict = {}
    for (mm, cat), (i6, p6) in per.fasce.items():
        pi, pp = _prezzi(listino, cat)
        fi, fp = P.fattore(mm)
        i6, p6 = list(i6), list(p6)
        for mid in escludi:
            v = per.per_membro.get(mid, {}).get(mm)
            if v and v[0] == cat:
                for f in range(FASCE):
                    i6[f] -= v[2][f]
                    p6[f] -= v[3][f]
        out[mm] = out.get(mm, 0.0) + fi * sum(pi[f] * i6[f] for f in range(FASCE)) \
            + fp * sum(pp[f] * p6[f] for f in range(FASCE))
    return out


def premio_medio_tipo(P: Partita, p: int, listino: dict, tipo) -> dict:
    per = P.periodi.get(p)
    acc: dict = {}
    for mesi in (per.per_membro.values() if per else []):
        for mm, (c, t, i6, p6) in mesi.items():
            if t != tipo:
                continue
            pi, pp = _prezzi(listino, c)
            fi, fp = P.fattore(mm)
            a = acc.setdefault(mm, [0.0, 0])
            a[0] += fi * sum(pi[f] * i6[f] for f in range(FASCE)) + fp * sum(pp[f] * p6[f] for f in range(FASCE))
            a[1] += 1
    return {mm: s / n for mm, (s, n) in acc.items() if n}


def premi_modello(cartella, decisioni: dict | None = None) -> dict:
    """Premi per mese: modello (decisioni None = giocate) e veri dai saldi registrati."""
    P = partita(cartella)
    stima: dict = {}
    for p in P.periodi:
        for mm, v in premi_periodo_mese(P, p, _listino_di((decisioni or {}).get(p), P, p)).items():
            stima[mm] = stima.get(mm, 0.0) + v
    return {"stima": stima, "veri": {mm: -P.turni[t].movimenti.get("premio", 0) / 100 for mm, t in P.saldi.items()}}


@dataclass
class Scenario:
    nome: str = "base"
    acconto_fattore: dict = field(default_factory=dict)   # mese0 -> fattore sull'acconto
    uscite: dict = field(default_factory=dict)            # id -> tick da cui è fuori
    tutte_accettate: bool = False
    accettate_fino_al: date | None = None


def pavimento(cfg: config.Config, giorno: date) -> float:
    try:
        mese, gg = (int(x) for x in str(cfg.PONTE_FINO_AL).split("-")[:2])
        limite = date(giorno.year, mese, gg)
    except (ValueError, TypeError):
        limite = date(giorno.year, 1, 1)
    return -cfg.PONTE_FIDO_INIZIO_EUR if giorno <= limite else 0.0


def _offerte(dec) -> dict:
    return {o.get("candidate_id"): _num(o.get("bonus_eur")) for o in come_lista(come_dict(dec).get("offerte")) if isinstance(o, dict)}


def _perm(dec) -> dict:
    pm = come_dict(come_dict(dec).get("permanenza"))
    return {"non_impresa": _num(pm.get("non_impresa_eur_mese")), "impresa": _num(pm.get("impresa_eur_mese"))}


def _cat(c) -> str:
    return c if c in CATEGORIE else "non_impresa"


def _rapporto_condivisa(P: Partita, p: int, via: set) -> float:
    per = P.periodi.get(p)
    if per is None or per.ore == 0 or not via:
        return 1.0
    ti, tp = array("d", [0.0] * per.ore), array("d", [0.0] * per.ore)
    for mid in via:
        s = per.imprese_ora.get(mid)
        if s:
            for h in range(per.ore):
                ti[h] += s[0][h]
                tp[h] += s[1][h]
    prima = sum(min(per.imm_ora[h], per.pre_ora[h]) for h in range(per.ore))
    dopo = sum(min(max(0.0, per.imm_ora[h] - ti[h]), max(0.0, per.pre_ora[h] - tp[h])) for h in range(per.ore))
    return dopo / prima if prima > 0 else 1.0


def contributo_condivisa(P: Partita, p: int) -> dict:
    """Per ogni impresa del periodo p: kWh di condivisa persi se se ne va da sola."""
    per = P.periodi.get(p)
    if per is None:
        return {}
    base = sum(min(per.imm_ora[h], per.pre_ora[h]) for h in range(per.ore))
    return {mid: base - sum(min(max(0.0, per.imm_ora[h] - imm[h]), max(0.0, per.pre_ora[h] - pre[h]))
                            for h in range(per.ore))
            for mid, (imm, pre) in per.imprese_ora.items()}


def incentivo_per_mese(P: Partita) -> dict:
    """Incentivo per mese dal cumulato, diviso sulle ore; ore non osservate al ritmo dell'ultimo turno."""
    out: dict = {}
    prec, ritmo = 0.0, 0.0
    for t in P.ticks[1:]:
        ytd = P.turni[t].ytd.get("incentivo_maturato", prec)
        inc, prec = ytd - prec, ytd
        per = P.periodi.get(t - 1)
        if per is None or per.ore == 0:
            continue
        for mm, ore in per.ore_mese.items():
            out[mm] = out.get(mm, 0.0) + inc * ore / per.ore
        ritmo = inc / per.ore
    ini, fine = P.periodo_decisione(P.ticks[-1])
    h = ini
    while ini and fine and h < fine:
        out[h.month - 1] = out.get(h.month - 1, 0.0) + ritmo
        h += timedelta(hours=1)
    return {"stima": out, "veri": {mm: P.turni[t].estratti[mm].get("incentivo_maturato_eur", 0.0)
                                   for mm, t in P.saldi.items()}}


def simula(cartella, decisioni: dict | None = None, cfg: config.Config | None = None,
           scenario: Scenario | None = None, fino_a: int | None = None) -> dict:
    """Cassa per turno con decisioni alternative (tick -> decisione; mancanti = giocate) e uno scenario.
    fino_a=t: si ferma alla cassa del turno t (il ciclo chiuso conosce solo le decisioni < t)."""
    P = partita(cartella)
    cfg = cfg or config.C
    sc = scenario or Scenario()
    decisioni = decisioni or {}
    r = cfg.INTERESSE_MESE
    ticks = [t for t in P.ticks if fino_a is None or t <= fino_a]

    def dec_di(t):
        return decisioni.get(t, P.decisioni_giocate.get(t))

    def via_al(p):
        return frozenset(mid for mid, tx in sc.uscite.items() if p >= tx)

    premi_gioc, premi_nuovi = {}, {}
    for p in P.periodi:
        for mm, v in premi_periodo_mese(P, p, _listino_di(P.decisioni_giocate.get(p), P, p)).items():
            premi_gioc[mm] = premi_gioc.get(mm, 0.0) + v
        for mm, v in premi_periodo_mese(P, p, _listino_di(dec_di(p), P, p), via_al(p)).items():
            premi_nuovi[mm] = premi_nuovi.get(mm, 0.0) + v

    rate_delta, rate_vere, ipotetici = {}, {}, []
    for t in P.ticks:
        if t - 1 not in P.turni:
            continue
        tu, prima = P.turni[t], P.turni[t - 1]
        mese_ing = prima.inizio.month - 1 if prima.inizio else None
        if mese_ing is None:
            continue
        off_nuove = _offerte(dec_di(t - 1))
        entrati = {mid for mid, _ in tu.entrati}
        for mid, b_vero in tu.entrati:
            b_nuovo = off_nuove.get(mid, b_vero)
            for k in range(3):
                rate_vere[mese_ing + k] = rate_vere.get(mese_ing + k, 0.0) + b_vero / 3
                rate_delta[mese_ing + k] = rate_delta.get(mese_ing + k, 0.0) + (b_nuovo - b_vero) / 3
        if sc.tutte_accettate and (sc.accettate_fino_al is None or prima.inizio.date() <= sc.accettate_fino_al):
            for mid, b in off_nuove.items():
                if mid in entrati or mid not in prima.candidati:
                    continue
                for k in range(3):
                    rate_delta[mese_ing + k] = rate_delta.get(mese_ing + k, 0.0) + b / 3
                ipotetici.append((t, _cat(prima.candidati[mid][0]), prima.candidati[mid][1]))

    premi_ipo: dict = {}
    for t_ing, _c, tipo in ipotetici:
        for p in P.periodi:
            if p >= t_ing:
                for mm, v in premio_medio_tipo(P, p, _listino_di(dec_di(p), P, p), tipo).items():
                    premi_ipo[mm] = premi_ipo.get(mm, 0.0) + v

    acc_uscite: dict = {}
    if sc.uscite:
        num, den, ultimo = {}, {}, 1.0
        for p, per in P.periodi.items():
            ultimo = _rapporto_condivisa(P, p, set(via_al(p)))
            for mm, ore in per.ore_mese.items():
                num[mm] = num.get(mm, 0.0) + ore * ultimo
                den[mm] = den.get(mm, 0.0) + ore
        acc_uscite = {mm: num[mm] / den[mm] for mm in num if den[mm] > 0}
        acc_uscite["_ultimo"] = ultimo

    cassa, sociale_pagato, premi_pagati, cassa_sim = [], 0.0, 0.0, None
    for t in ticks:
        tu = P.turni[t]
        if cassa_sim is None:
            cassa_sim = float(tu.cassa)
            cassa.append(cassa_sim)
            continue
        dec_prec = dec_di(t - 1)
        soc = _num(come_dict(dec_prec).get("sociale_eur"))
        sociale_pagato += soc
        mov = tu.movimenti
        delta = 100 * cfg.QUOTA_INGRESSO_EUR * sum(1 for ti, _, _ in ipotetici if ti == t)
        mesi_saldo = [mm for mm, ts in P.saldi.items() if ts == t]
        for mm in mesi_saldo:
            dp = premi_nuovi.get(mm, 0.0) - premi_gioc.get(mm, 0.0) + premi_ipo.get(mm, 0.0)
            premi_pagati += -mov.get("premio", 0) / 100 + dp
            delta -= 100 * (dp + rate_delta.get(mm, 0.0))
            delta -= (1 - sc.acconto_fattore.get(mm, 1.0) * acc_uscite.get(mm, 1.0)) * mov.get("acconto", 0)
            pn, pg = _perm(dec_prec), _perm(P.decisioni_giocate.get(t - 1, dec_prec))
            n_cat = {c: 0 for c in CATEGORIE}
            for c, _tipo in tu.membri.values():
                n_cat[_cat(c)] += 1
            usciti = [mid for mid in via_al(t - 1) if mid in tu.membri]
            ipo = {c: sum(1 for ti, cc, _ in ipotetici if ti <= t and cc == c) for c in CATEGORIE}
            for c in CATEGORIE:
                n_usc = sum(1 for mid in usciti if _cat(tu.membri[mid][0]) == c)
                delta -= 100 * (n_cat[c] * (pn[c] - pg[c]) - n_usc * pn[c] + ipo[c] * pn[c])
            delta -= 100 * cfg.GESTIONE_MEMBRO_MESE * (sum(ipo.values()) - len(usciti))
        cassa_pre = cassa_sim + sum(v for k, v in mov.items() if k not in VOCI_FUORI_SALDO) + delta - round(soc * 100)
        interesse = 0.0
        if mesi_saldo or "interesse" in mov:
            vero = mov.get("interesse", 0)
            interesse = vero - r / (1 - r) * (max(0.0, -cassa_pre) - max(0.0, -(tu.cassa - vero)))
        cassa_sim = cassa_pre + interesse
        cassa.append(cassa_sim)

    out = {"cassa_eur": [c / 100 for c in cassa], "ticks": ticks, "sociale_pagato_eur": sociale_pagato,
           "premi_pagati_eur": premi_pagati}
    if fino_a is not None and fino_a < P.ticks[-1]:
        return out

    # saldi dopo l'ultima decisione (stimati)
    t_last = P.ticks[-1]
    dec_last = dec_di(t_last)
    soc_last = _num(come_dict(dec_last).get("sociale_eur"))
    cassa_fine = cassa_sim - round(soc_last * 100)
    inc = incentivo_per_mese(P)["stima"]
    ultimo_saldato = max(P.saldi) if P.saldi else -1
    ini, fine = P.periodo_decisione(t_last)
    mese_fine = (fine - timedelta(hours=1)).month - 1 if fine else ultimo_saldato
    premi_fine: dict = {}
    for p in P.periodi:
        for mm, v in premi_periodo_mese(P, p, _listino_di(dec_di(p), P, p), via_al(p)).items():
            if mm > ultimo_saldato:
                premi_fine[mm] = premi_fine.get(mm, 0.0) + v
    for mm, v in premi_ipo.items():
        if mm > ultimo_saldato:
            premi_fine[mm] = premi_fine.get(mm, 0.0) + v
    if P.periodi and ini and fine:
        up = max(P.periodi)
        if P.periodi[up].ore:
            per_ora = sum(premi_periodo_mese(P, up, _listino_di(dec_last, P, t_last), via_al(t_last)).values()) \
                / P.periodi[up].ore
            h = ini
            while h < fine:
                premi_fine[h.month - 1] = premi_fine.get(h.month - 1, 0.0) + per_ora
                h += timedelta(hours=1)
    n_cat = {c: 0 for c in CATEGORIE}
    for mid, (c, _t) in P.turni[t_last].membri.items():
        if mid not in via_al(t_last):
            n_cat[_cat(c)] += 1
    for _ti, c, _ in ipotetici:
        n_cat[c] += 1
    pn = _perm(dec_last)
    saldi_stimati = []
    for mm in range(ultimo_saldato + 1, mese_fine + 1):
        acconto = cfg.QUOTA_ACCONTO * inc.get(mm, 0.0) * sc.acconto_fattore.get(mm, 1.0) \
            * acc_uscite.get(mm, acc_uscite.get("_ultimo", 1.0))
        premi = premi_fine.get(mm, 0.0)
        gestione = cfg.GESTIONE_FISSA_MESE + cfg.GESTIONE_MEMBRO_MESE * sum(n_cat.values())
        perm = sum(n_cat[c] * pn[c] for c in CATEGORIE)
        rate = rate_vere.get(mm, 0.0) + rate_delta.get(mm, 0.0)
        saldo = acconto - premi - gestione - perm - rate
        cassa_fine += 100 * saldo
        interesse = r / (1 - r) * max(0.0, -cassa_fine)
        cassa_fine -= interesse
        premi_pagati += premi
        saldi_stimati.append({"mese": mm + 1, "acconto": round(acconto, 2), "premi": round(premi, 2),
                              "gestione": round(gestione, 2), "permanenza": round(perm, 2),
                              "rate_bonus": round(rate, 2), "interessi": round(interesse / 100, 2),
                              "saldo": round(saldo - interesse / 100, 2)})
    out.update({"sociale_totale_eur": sociale_pagato + soc_last, "saldi_stimati": saldi_stimati,
                "cassa_fine_anno_eur": cassa_fine / 100, "premi_totali_stimati_eur": premi_pagati,
                "incentivo_anno_stimato_eur": sum(inc.values()),
                "conguaglio_stimato_eur": (1 - cfg.QUOTA_ACCONTO) * sum(inc.values())})
    return out


def indicatori(cartella, sim: dict, cfg: config.Config | None = None) -> dict:
    """Cassa minima, sotto il pavimento (−PONTE_FIDO_INIZIO_EUR fino a PONTE_FINO_AL, poi 0), sotto metà fido,
    cassa a fine anno. La cassa di un turno è datata al giorno prima del suo inizio (dopo i movimenti del
    periodo precedente)."""
    P = partita(cartella)
    cfg = cfg or config.C
    fido = max((P.turni[t].fido for t in P.ticks), default=0.0)
    punti = []
    for i, (t, c) in enumerate(zip(sim["ticks"], sim["cassa_eur"])):
        ini = P.turni[t].inizio
        g = ini.date() if ini else date(P.anno, 1, 1)
        punti.append((t, g - timedelta(days=1) if i else g, c))
    if "cassa_fine_anno_eur" in sim:
        _ini, fine = P.periodo_decisione(P.ticks[-1])
        punti.append(("fine", (fine - timedelta(hours=1)).date() if fine else date(P.anno, 12, 31),
                      sim["cassa_fine_anno_eur"]))
    minimo = min(punti, key=lambda x: x[2])
    sotto_pav = [t for t, g, c in punti if c < pavimento(cfg, g) - 1e-9]
    sotto_meta = [t for t, g, c in punti if c < -cfg.CRISI_ROSSO_FIDO * fido - 1e-9]
    return {"cassa_minima_eur": round(minimo[2], 2), "turno_minimo": minimo[0],
            "sotto_pavimento": bool(sotto_pav), "turni_sotto_pavimento": sotto_pav,
            "sotto_meta_fido": bool(sotto_meta), "turni_sotto_meta_fido": sotto_meta,
            "cassa_fine_anno_eur": round(sim.get("cassa_fine_anno_eur", punti[-1][2]), 2), "fido_eur": fido}


# ---------------------------------------------------------------- ciclo chiuso

def _uguali(a, b) -> bool:
    if isinstance(a, dict) and isinstance(b, dict):
        return set(a) == set(b) and all(_uguali(a[k], b[k]) for k in a)
    if isinstance(a, list) and isinstance(b, list):
        return len(a) == len(b) and all(_uguali(x, y) for x, y in zip(a, b))
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return abs(a - b) <= 1e-6
    return a == b


def ciclo_chiuso(cartella, cfg: config.Config | None = None, scenario: Scenario | None = None,
                 parametri_diario: bool = True, ctx_fn=None) -> dict:
    """Rigioca la partita con `cfg`: a ogni turno l'osservazione riceve cassa e debito simulati, listino e
    permanenza decisi al turno prima, sociale dell'anno coerente, niente membri usciti nello scenario; poi
    contesto.prepara → strategia.decide → parametri Gemini del diario (come replay_fedele) → sicurezza.valida."""
    from cer import contesto
    from cer import sicurezza
    from cer import strategia
    P = partita(cartella)
    cfg = cfg or config.C
    sc = scenario or Scenario()
    strategia.memoria.clear()
    contesto.azzera()
    decisioni, par = {}, None
    soc_gioc = soc_nuovo = 0.0
    uguali, tempi = 0, []
    for t in P.ticks:
        obs = P.osservazione(t)
        cer = obs.get("cer") if isinstance(obs.get("cer"), dict) else None
        if cer is not None:
            cassa = round(simula(P, decisioni, cfg, sc, fino_a=t)["cassa_eur"][-1] * 100)
            cer["cash_cents"], cer["debt_cents"] = cassa, max(0, -cassa)
            if t - 1 in decisioni:
                dp = decisioni[t - 1]
                cer["listino"], cer["permanenza"] = dp["listino"], dp["permanenza"]
                soc_gioc += _num(come_dict(P.decisioni_giocate.get(t - 1)).get("sociale_eur"))
                soc_nuovo += _num(dp.get("sociale_eur"))
                ytd = cer.get("year_to_date")
                if isinstance(ytd, dict) and "sociale" in ytd:
                    ytd["sociale"] = round(_num(ytd["sociale"]) + soc_nuovo - soc_gioc, 2)
            via = {mid for mid, tx in sc.uscite.items() if t >= tx}
            if via and isinstance(cer.get("members"), list):
                cer["members"] = [m for m in cer["members"] if not (isinstance(m, dict) and m.get("id") in via)]
        t0 = time.time()
        ctx = ctx_fn(obs, P.match_start, cfg) if ctx_fn else contesto.prepara(obs, P.match_start, cfg)
        d = strategia.decide(obs, None, ctx)
        diario = P.diari.get(t, {})
        if parametri_diario:
            if isinstance(diario.get("gemini"), dict):
                par = diario["gemini"]
            if par is not None and (diario.get("gemini") or diario.get("gemini_errore") or diario.get("gemini_saltato")):
                d = strategia.applica_proposta(d, par)
        d = sicurezza.valida(d, obs, [], ctx)
        tempi.append(time.time() - t0)
        if hasattr(contesto, "dopo_decisione"):
            contesto.dopo_decisione(obs, d, ctx)
        decisioni[t] = d
        if t in P.decisioni_giocate and _uguali(P.decisioni_giocate[t], d):
            uguali += 1
        del obs
    sim = simula(P, decisioni, cfg, sc)
    return {"simulazione": sim, "indicatori": indicatori(P, sim, cfg), "decisioni": decisioni,
            "uguali_alle_giocate": uguali, "turni": len(P.ticks), "tempo_max_s": max(tempi or [0.0]),
            "scenario": sc.nome}


if __name__ == "__main__":
    import sys
    cart = sys.argv[1] if len(sys.argv) > 1 else str(REGISTRAZIONI / "m261219-89cb5b")
    r = ricostruisci(cart)
    print(f"ricostruzione: {r['turni']} turni, differenza massima {r['max_differenza_cent']} centesimi")
    pm = premi_modello(cart)
    for mm in sorted(pm["veri"]):
        v, s = pm["veri"][mm], pm["stima"].get(mm, 0.0)
        print(f"  mese {mm + 1:2d}: premi veri {v:10.2f}  modello {s:10.2f}  ({100 * (s - v) / v if v else 0:+.2f}%)")
    sim = simula(cart, None, config.Config())
    print(json.dumps(indicatori(cart, sim, config.Config()), indent=1))
    print(json.dumps(sim["saldi_stimati"], indent=1))
