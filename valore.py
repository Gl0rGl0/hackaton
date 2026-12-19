"""Valore in avanti di un membro o di un candidato (piano, sezione 2a e pacchetto C punto 4).

Prima versione, subito usabile dal pacchetto D: tabella dell'incentivo lordo che un membro tipico di ogni tipo
porta in ogni mese dell'anno (stima sui profili orari della manche 1), scalata sulla taglia dichiarata del
candidato rispetto alla taglia tipica del suo tipo e integrata sui giorni che restano fino a fine partita.

Correzione leggera (seconda versione, ridotta): se si conosce la tariffa del periodo (incentivo maturato su
energia condivisa) la tabella si scala sulla tariffa, entro ±30%.

Nessun numero di scenario: le date di fine partita vengono dal calendario di match_start, altrimenti da
n_ticks × tick_days, altrimenti dal 31 dicembre dell'anno. Mai eccezioni: in caso di dati rotti torna zero.
"""
from __future__ import annotations

import calendar as _cal
import json
import math
from datetime import date, timedelta
from pathlib import Path

# Incentivo lordo per mese (€, gennaio..dicembre) portato da un membro TIPICO di ogni tipo.
# Industria: ~5.200 € l'anno; presa a febbraio ne porta ~5.100, a maggio 4.200, a fine agosto 1.400,
# a fine ottobre 300 (piano, 2a). Le altre forme seguono la stagione: i consumatori diurni rendono da marzo,
# i produttori già d'inverno (tutta l'immissione invernale è condivisa).
_FORMA_CONSUMO = [100, 150, 300, 450, 700, 700, 700, 700, 550, 550, 150, 150]          # somma 5.200
_FORMA_PRODUZIONE = [180, 200, 230, 230, 210, 200, 200, 200, 220, 230, 200, 200]       # somma 2.500


def _scala(forma: list[float], totale: float) -> list[float]:
    s = sum(forma)
    return [x * totale / s for x in forma]


def _mix(a: list[float], b: list[float], peso_a: float, totale: float) -> list[float]:
    return _scala([peso_a * x / sum(a) + (1 - peso_a) * y / sum(b) for x, y in zip(a, b)], totale)


TABELLA_MESE = {
    "piccola_industria": _scala(_FORMA_CONSUMO, 5200.0),
    "produttore_immissione_totale": _scala(_FORMA_PRODUZIONE, 2500.0),
    "pmi_consumatrice": _scala(_FORMA_CONSUMO, 1300.0),
    "pmi_prosumer": _mix(_FORMA_CONSUMO, _FORMA_PRODUZIONE, 0.5, 750.0),
    "famiglia_consumatrice": _scala(_FORMA_CONSUMO, 120.0),
    "famiglia_prosumer": _mix(_FORMA_CONSUMO, _FORMA_PRODUZIONE, 0.4, 120.0),
}
_RISERVA_TIPO = _scala(_FORMA_CONSUMO, 120.0)  # tipo sconosciuto: come una famiglia

# Taglia DICHIARATA tipica (mediana dei candidati delle 4 partite registrate): kWp e consumo annuo in kWh.
TAGLIA_TIPICA = {
    "famiglia_consumatrice": (0.0, 2981.0),
    "famiglia_prosumer": (4.5, 3150.0),
    "pmi_consumatrice": (0.0, 18540.0),
    "pmi_prosumer": (31.0, 15446.0),
    "piccola_industria": (105.0, 158000.0),
    "produttore_immissione_totale": (22.5, 0.0),
}
# Consumo reale su dichiarato, per tipo (piano, 2a). Serve a confrontare una taglia dichiarata con una misurata
# (profilo["misurato"]=True): la taglia tipica è dichiarata, quindi un profilo misurato si riporta al dichiarato.
SCONTO_DICHIARAZIONI = {
    "famiglia_consumatrice": 0.91, "pmi_consumatrice": 0.99, "piccola_industria": 0.81,
    "famiglia_prosumer": 0.55, "pmi_prosumer": 0.37, "produttore_immissione_totale": 0.8,
}
# quanto del valore viene dai consumi (il resto dall'impianto) per tipo
PESO_CONSUMO = {
    "famiglia_consumatrice": 1.0, "pmi_consumatrice": 1.0, "piccola_industria": 1.0,
    "famiglia_prosumer": 0.4, "pmi_prosumer": 0.5, "produttore_immissione_totale": 0.0,
}
RAPPORTO_MIN, RAPPORTO_MAX = 0.2, 4.0
# Produzione fotovoltaica relativa per mese (gennaio..dicembre): proietta sul resto dell'anno i premi pagati
# sull'immissione, che d'estate è circa tre volte quella d'inverno.
FORMA_SOLE = [0.45, 0.6, 0.85, 1.05, 1.25, 1.35, 1.4, 1.25, 1.0, 0.75, 0.5, 0.4]
TARIFFA_TABELLA = 0.19       # tariffa media su cui è stimata la tabella
CORREZIONE_TARIFFA = (0.7, 1.3)


def _costanti_apprese() -> dict:
    """Valori facoltativi da costanti_apprese.json (pacchetto E): solo lo sconto sulle dichiarazioni."""
    try:
        d = json.loads((Path(__file__).parent / "costanti_apprese.json").read_text())
        s = d.get("sconto_dichiarazioni") if isinstance(d, dict) else None
        if isinstance(s, dict):
            return {k: float(v) for k, v in s.items()
                    if isinstance(k, str) and isinstance(v, (int, float)) and not isinstance(v, bool)
                    and 0.2 <= float(v) <= 1.5}
    except Exception:  # noqa: BLE001
        pass
    return {}


_SCONTO_APPRESO = _costanti_apprese()


def _num(x, default: float = 0.0) -> float:
    if isinstance(x, bool):
        return default
    try:
        v = float(x)
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) else default


def _data(x) -> date | None:
    try:
        return date.fromisoformat(str(x)[:10])
    except (TypeError, ValueError):
        return None


def _d(x) -> dict:
    return x if isinstance(x, dict) else {}


# ------------------------------------------------------------------ calendario

def periodi(ctx: dict | None, dal: date | None = None) -> list[tuple[date, date]]:
    """Periodi (inizio, fine inclusa) della partita che finiscono da `dal` in poi; il primo è tagliato a `dal`.
    Fonte: calendario di match_start; poi n_ticks × tick_days da tick_start; poi passi da 15 giorni fino al 31/12."""
    ctx = _d(ctx)
    ms = _d(ctx.get("match_start"))
    out: list[tuple[date, date]] = []
    for p in ms.get("calendar") or []:
        p = _d(p)
        a, b = _data(p.get("from")), _data(p.get("to"))
        if a and b and b >= a:
            out.append((a, b))
    out.sort()
    if not out:
        inizio = _data(ctx.get("tick_start")) or dal
        n = int(_num(ms.get("n_ticks") or ctx.get("n_ticks"), 0))
        g = int(_num(ms.get("tick_days") or ctx.get("tick_days"), 0))
        if inizio and n > 0 and g > 0:
            t0 = inizio - timedelta(days=g * int(_num(ctx.get("tick"), 0)))
            out = [(t0 + timedelta(days=g * i), t0 + timedelta(days=g * (i + 1) - 1)) for i in range(n)]
        elif dal:
            fine, a = date(dal.year, 12, 31), dal
            while a <= fine:
                b = min(a + timedelta(days=14), fine)
                out.append((a, b))
                a = b + timedelta(days=1)
    if dal is None:
        return out
    return [(max(a, dal), b) for a, b in out if b >= dal]


def fine_partita(ctx: dict | None, dal: date | None = None) -> date | None:
    p = periodi(ctx, dal)
    return p[-1][1] if p else None


def _eur_tra(mensile: list[float], a: date, b: date) -> float:
    """Somma della tabella mensile sui giorni da a a b inclusi (quota giornaliera del mese)."""
    tot, giorno = 0.0, a
    while giorno <= b:
        gm = _cal.monthrange(giorno.year, giorno.month)[1]
        fine_mese = date(giorno.year, giorno.month, gm)
        ultimo = min(b, fine_mese)
        tot += mensile[giorno.month - 1] * ((ultimo - giorno).days + 1) / gm
        giorno = ultimo + timedelta(days=1)
    return tot


# ------------------------------------------------------------------ taglia

def rapporto_taglia(profilo: dict) -> float:
    """Taglia del profilo rispetto al tipico del suo tipo, fra RAPPORTO_MIN e RAPPORTO_MAX."""
    p = _d(profilo)
    tipo = str(p.get("tipo"))
    kwp_t, cons_t = TAGLIA_TIPICA.get(tipo, (0.0, 0.0))
    sconto = _SCONTO_APPRESO.get(tipo, SCONTO_DICHIARAZIONI.get(tipo, 0.8))
    kwp = max(0.0, _num(p.get("kwp")))
    cons = max(0.0, _num(p.get("consumo_kwh")))
    if p.get("misurato"):  # consumo misurato: lo si riporta al dichiarato equivalente
        cons = cons / sconto if sconto > 0 else cons
    w = PESO_CONSUMO.get(tipo, 1.0)
    r_cons = cons / cons_t if cons_t > 0 else (1.0 if w > 0 else 0.0)
    # impianti: rendimento meno che proporzionale (oltre una certa taglia l'immissione non trova consumo)
    r_kwp = (kwp / kwp_t) ** 0.8 if kwp_t > 0 and kwp > 0 else (0.0 if kwp_t > 0 else 1.0)
    if w >= 1.0 and cons_t > 0 and cons <= 0:
        return 0.0  # consumatore senza consumo dichiarato: nessun valore certo
    r = w * r_cons + (1 - w) * r_kwp
    if r <= 0:
        return 0.0
    return min(max(r, RAPPORTO_MIN), RAPPORTO_MAX)


def sole_resto(dal, fine, giorni_turno: float) -> float:
    """Produzione dei giorni da `dal` a `fine` divisa per quella di un turno di `giorni_turno` giorni nel mese
    di `dal`: moltiplica i premi sull'immissione del turno per avere quelli del resto della partita."""
    a, b = _data(dal), _data(fine)
    if not a or not b or b < a or giorni_turno <= 0:
        return 1.0
    oggi = FORMA_SOLE[a.month - 1] * giorni_turno
    mensile = [x * _cal.monthrange(a.year, i + 1)[1] for i, x in enumerate(FORMA_SOLE)]
    return _eur_tra(mensile, a, b) / oggi if oggi > 0 else 1.0


def _correzione_tariffa(profilo: dict, ctx: dict) -> float:
    t = _num(_d(profilo).get("tariffa"), 0.0) or _num(_d(ctx).get("tariffa"), 0.0)
    if t <= 0:
        return 1.0
    lo, hi = CORREZIONE_TARIFFA
    return min(max(t / TARIFFA_TABELLA, lo), hi)


# ------------------------------------------------------------------ valore

def in_avanti(profilo: dict, ctx: dict) -> dict:
    """profilo: {"tipo", "kwp", "consumo_kwh", "batteria_kwh"} (valori dichiarati o misurati) e facoltativi
    "dal" (data da cui conta il valore, default ctx["tick_start"] o il primo periodo), "al" (data di fine),
    "misurato" (consumo misurato invece che dichiarato), "tariffa" (€/kWh del periodo).
    Ritorna {"incentivo_eur": incentivo lordo atteso nel resto dell'anno, "per_periodo": [eur per turno rimasto],
             "kwh_condivisi": kwh nel resto dell'anno}."""
    vuoto = {"incentivo_eur": 0.0, "per_periodo": [], "kwh_condivisi": 0.0}
    try:
        p, ctx = _d(profilo), _d(ctx)
        tipo = str(p.get("tipo"))
        mensile = TABELLA_MESE.get(tipo, _RISERVA_TIPO)
        dal = _data(p.get("dal")) or _data(ctx.get("tick_start"))
        per = periodi(ctx, dal)
        if not per:
            return vuoto
        al = _data(p.get("al"))
        if al:
            per = [(a, min(b, al)) for a, b in per if a <= al]
        fattore = rapporto_taglia(p) * _correzione_tariffa(p, ctx)
        per_periodo = [round(_eur_tra(mensile, a, b) * fattore, 2) for a, b in per]
        tot = sum(per_periodo)
        tariffa = _num(p.get("tariffa"), 0.0) or _num(ctx.get("tariffa"), 0.0) or TARIFFA_TABELLA
        return {"incentivo_eur": round(tot, 2), "per_periodo": per_periodo,
                "kwh_condivisi": round(tot / tariffa, 1) if tariffa > 0 else 0.0}
    except Exception:  # noqa: BLE001  (il valore non deve mai far perdere il turno)
        return vuoto


def tipico(tipo: str, ctx: dict, dal=None) -> dict:
    """Valore in avanti di un membro di taglia tipica del tipo (usato dalle campagne)."""
    kwp, cons = TAGLIA_TIPICA.get(tipo, (0.0, 0.0))
    return in_avanti({"tipo": tipo, "kwp": kwp, "consumo_kwh": cons, "dal": dal}, ctx)
