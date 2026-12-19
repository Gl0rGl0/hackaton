"""Scelta delle offerte come problema dello zaino: massimo valore atteso con budget e numero massimo di offerte.

Usa Pyomo + GLPK se ci sono (con un tempo massimo), altrimenti un greedy equivalente per questi
dati (pesi piccoli rispetto al budget). Se il solver fallisce si torna sempre al greedy.
"""
from __future__ import annotations

import logging
import shutil

log = logging.getLogger("ottimizza")
TEMPO_SOLVER_S = 5


def _greedy(voci, budget, max_n, uso=None, capacita=None) -> list[str]:
    """Greedy: ogni voce prende solo la parte di valore che trova ancora capacità libera per fascia."""
    def riempi(ordine):
        scelti, spesa, val = [], 0.0, 0.0
        libera = list(capacita) if capacita else None
        for cid, v, c in ordine:
            if len(scelti) >= max_n:
                break
            if v <= 0 or spesa + c > budget:
                continue
            if libera is not None and uso and cid in uso:
                richiesto = uso[cid]
                tot = sum(richiesto)
                preso = sum(min(r, max(l, 0.0)) for r, l in zip(richiesto, libera))
                if tot > 0 and preso / tot < 0.25:
                    continue  # le fasce dove porterebbe energia sono già piene
                v = v * (preso / tot if tot > 0 else 1.0)
                libera = [l - min(r, max(l, 0.0)) for r, l in zip(richiesto, libera)]
            scelti.append(cid)
            spesa += c
            val += v
        return scelti, val

    a = riempi(sorted(voci, key=lambda x: -x[1] / max(x[2], 1e-6)))
    b = riempi(sorted(voci, key=lambda x: -x[1]))
    return (a if a[1] >= b[1] else b)[0]


def _pyomo(voci, budget, max_n, uso=None, capacita=None) -> list[str] | None:
    try:
        import pyomo.environ as pyo
    except ImportError:
        return None
    if not shutil.which("glpsol"):
        return None
    try:
        m = pyo.ConcreteModel()
        idx = range(len(voci))
        m.x = pyo.Var(idx, domain=pyo.Binary)
        m.obj = pyo.Objective(expr=sum(voci[i][1] * m.x[i] for i in idx), sense=pyo.maximize)
        m.budget = pyo.Constraint(expr=sum(voci[i][2] * m.x[i] for i in idx) <= budget)
        m.numero = pyo.Constraint(expr=sum(m.x[i] for i in idx) <= max_n)
        if uso and capacita:  # energia attesa per fascia entro lo spazio libero (con un 50% di tolleranza)
            fasce = range(len(capacita))
            m.fascia = pyo.Constraint(fasce, rule=lambda mm, f: sum(
                uso.get(voci[i][0], [0.0] * len(capacita))[f] * mm.x[i] for i in idx) <= 1.5 * capacita[f] + 1e-6)
        solver = pyo.SolverFactory("glpk")
        solver.options["tmlim"] = TEMPO_SOLVER_S
        ris = solver.solve(m, load_solutions=False)
        if str(ris.solver.termination_condition) not in ("optimal", "feasible"):
            return None
        m.solutions.load_from(ris)
        return [voci[i][0] for i in idx if (pyo.value(m.x[i]) or 0) > 0.5]
    except Exception as e:  # noqa: BLE001
        log.warning("solver non disponibile (%r): uso il greedy", e)
        return None


def zaino(voci: list[tuple[str, float, float]], budget: float, max_n: int,
          uso: dict[str, list[float]] | None = None, capacita: list[float] | None = None) -> tuple[list[str], str]:
    """voci = (id, valore, costo); uso[id] = energia condivisa attesa per fascia (già pesata per la
    probabilità di accettare); capacita = spazio libero per fascia. Ritorna gli id scelti e il metodo."""
    voci = [v for v in voci if v[1] > 0 and 0 < v[2] <= budget]
    if not voci or max_n <= 0 or budget <= 0:
        return [], "vuoto"
    scelti = _pyomo(voci, budget, max_n, uso, capacita)
    if scelti is not None:
        return scelti, "pyomo+glpk"
    return _greedy(voci, budget, max_n, uso, capacita), "greedy"
