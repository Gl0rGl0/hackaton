"""Gemini sceglie solo i parametri della strategia: agente ADK, cadenza delle chiamate, consulta e gara fra modelli."""
from __future__ import annotations

import os


def numero_da_env(nome: str, default: float) -> float:
    """Variabile d'ambiente letta come numero; `default` se manca o non è un numero.

    Si legge a ogni chiamata e non all'import: le soglie si cambiano dal .env e i test le spostano a caldo."""
    try:
        return float(os.environ.get(nome, default))
    except ValueError:
        return default
