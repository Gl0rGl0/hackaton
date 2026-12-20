"""Scelta delle offerte come problema dello zaino: massimo valore atteso con budget e numero massimo di offerte.

Usa Pyomo + GLPK se ci sono (con un tempo massimo), altrimenti un greedy equivalente per questi
dati (pesi piccoli rispetto al budget). Se il solver fallisce si torna sempre al greedy.

Una *voce* è una terna (id del candidato, valore atteso, costo in €).
"""
from __future__ import annotations

import logging
import shutil

log = logging.getLogger("ottimizza")
TEMPO_SOLVER_S = 5
QUOTA_MINIMA_DI_ENERGIA_COLLOCATA = 0.25  # greedy: sotto un quarto dell'energia collocabile la voce si salta
TOLLERANZA_CAPACITA = 1.5                 # solver: l'energia attesa può superare lo spazio libero del 50%
COSTO_MINIMO_PER_RAPPORTO_EUR = 1e-6


def _riempi(voci_in_ordine, budget, max_n, uso, capacita) -> tuple[list[str], float]:
    """(id scelti, valore totale) prendendo le voci nell'ordine dato finché ci sono budget e posti. Ogni voce
    prende solo la parte di valore che trova ancora capacità libera per fascia."""
    scelti, spesa, valore_totale = [], 0.0, 0.0
    libera = list(capacita) if capacita else None
    for id_candidato, valore, costo in voci_in_ordine:
        if len(scelti) >= max_n:
            break
        if valore <= 0 or spesa + costo > budget:
            continue
        if libera is not None and uso and id_candidato in uso:
            richiesta = uso[id_candidato]
            richiesta_totale = sum(richiesta)
            collocata = sum(min(kwh, max(spazio, 0.0)) for kwh, spazio in zip(richiesta, libera))
            if richiesta_totale > 0 and collocata / richiesta_totale < QUOTA_MINIMA_DI_ENERGIA_COLLOCATA:
                continue  # le fasce dove porterebbe energia sono già piene
            valore = valore * (collocata / richiesta_totale if richiesta_totale > 0 else 1.0)
            libera = [spazio - min(kwh, max(spazio, 0.0)) for kwh, spazio in zip(richiesta, libera)]
        scelti.append(id_candidato)
        spesa += costo
        valore_totale += valore
    return scelti, valore_totale


def _greedy(voci, budget, max_n, uso=None, capacita=None) -> list[str]:
    """Due passate, una per valore al costo e una per valore: vince quella che raccoglie più valore."""
    per_valore_al_costo = sorted(voci, key=lambda voce: -voce[1] / max(voce[2], COSTO_MINIMO_PER_RAPPORTO_EUR))
    per_valore = sorted(voci, key=lambda voce: -voce[1])
    scelta_al_costo = _riempi(per_valore_al_costo, budget, max_n, uso, capacita)
    scelta_per_valore = _riempi(per_valore, budget, max_n, uso, capacita)
    return (scelta_al_costo if scelta_al_costo[1] >= scelta_per_valore[1] else scelta_per_valore)[0]


def _pyomo(voci, budget, max_n, uso=None, capacita=None) -> list[str] | None:
    """Soluzione esatta con Pyomo + GLPK; None se mancano, se il solver non chiude o se qualcosa va storto."""
    try:
        import pyomo.environ as pyo
    except ImportError:
        return None
    if not shutil.which("glpsol"):
        return None
    try:
        modello = pyo.ConcreteModel()
        indici = range(len(voci))
        modello.x = pyo.Var(indici, domain=pyo.Binary)  # x[i] = 1 se la voce i è scelta
        modello.obj = pyo.Objective(expr=sum(voci[i][1] * modello.x[i] for i in indici), sense=pyo.maximize)
        modello.budget = pyo.Constraint(expr=sum(voci[i][2] * modello.x[i] for i in indici) <= budget)
        modello.numero = pyo.Constraint(expr=sum(modello.x[i] for i in indici) <= max_n)
        if uso and capacita:  # energia attesa per fascia entro lo spazio libero (con un 50% di tolleranza)
            fasce = range(len(capacita))
            nessun_uso = [0.0] * len(capacita)
            modello.fascia = pyo.Constraint(fasce, rule=lambda mod, fascia: sum(
                uso.get(voci[i][0], nessun_uso)[fascia] * mod.x[i] for i in indici)
                <= TOLLERANZA_CAPACITA * capacita[fascia] + 1e-6)
        solver = pyo.SolverFactory("glpk")
        solver.options["tmlim"] = TEMPO_SOLVER_S
        risultato = solver.solve(modello, load_solutions=False)
        if str(risultato.solver.termination_condition) not in ("optimal", "feasible"):
            return None
        modello.solutions.load_from(risultato)
        return [voci[i][0] for i in indici if (pyo.value(modello.x[i]) or 0) > 0.5]
    except Exception as errore:  # noqa: BLE001
        log.warning("solver non disponibile (%r): uso il greedy", errore)
        return None


def zaino(voci: list[tuple[str, float, float]], budget: float, max_n: int,
          uso: dict[str, list[float]] | None = None, capacita: list[float] | None = None) -> tuple[list[str], str]:
    """voci = (id, valore, costo); uso[id] = energia condivisa attesa per fascia (già pesata per la
    probabilità di accettare); capacita = spazio libero per fascia. Ritorna gli id scelti e il metodo."""
    voci = [voce for voce in voci if voce[1] > 0 and 0 < voce[2] <= budget]
    if not voci or max_n <= 0 or budget <= 0:
        return [], "vuoto"
    scelti = _pyomo(voci, budget, max_n, uso, capacita)
    if scelti is not None:
        return scelti, "pyomo+glpk"
    return _greedy(voci, budget, max_n, uso, capacita), "greedy"
