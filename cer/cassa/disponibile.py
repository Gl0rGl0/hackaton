"""Quanto si può spendere nel turno. Formula della manche 1 (cassa − debito + fido − riserva) oppure, con
USA_CRISI, lo spendibile del semaforo di cassa (cassa netta − pavimento − riserva)."""
from __future__ import annotations

import math

from cer.cassa.semaforo import spendibile
from cer.comuni import come_dict, limite, numero
from cer.config import interruttore

RISERVA_CASSA_EUR = 1500.0  # non usiamo mai l'ultimo pezzo di fido


def disponibile(obs: dict, ctx: dict | None = None, rosso: bool = True) -> float:
    """Quanto possiamo spendere in questo turno senza avvicinarci troppo al fido.
    Con ctx e USA_CRISI (B1): cassa netta − pavimento − riserva, senza contare due volte il debito (quando la
    cassa è negativa debt_cents = −cash_cents). rosso=False: pavimento zero (sociale in più e campagne)."""
    if interruttore(ctx, "USA_CRISI"):
        return spendibile(obs, ctx, rosso=rosso)
    cer = come_dict(obs.get("cer"))
    cassa = numero(cer.get("cash_cents"), -math.inf) / 100
    debito = numero(cer.get("debt_cents")) / 100
    fido = numero(limite(obs, "fido_eur", 7500.0))
    return cassa - debito + fido - RISERVA_CASSA_EUR
