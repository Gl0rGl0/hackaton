"""Quanto si può spendere nel turno. Formula della manche 1 (cassa − debito + fido − riserva) oppure, con
USA_CRISI, lo spendibile del semaforo di cassa (cassa netta − pavimento − riserva)."""
from __future__ import annotations

import math

from cer.cassa.comune import FIDO_SE_MANCA_EUR
from cer.cassa.semaforo import spendibile
from cer.comuni import come_dict, limite, numero
from cer.config import interruttore

RISERVA_CASSA_EUR = 1500.0  # non usiamo mai l'ultimo pezzo di fido


def disponibile(obs: dict, ctx: dict | None = None, rosso: bool = True) -> float:
    """Quanto possiamo spendere in questo turno, in euro, senza avvicinarci troppo al fido.
    Con ctx e USA_CRISI (B1): cassa netta − pavimento − riserva, senza contare due volte il debito (quando la
    cassa è negativa debt_cents = −cash_cents). rosso=False: pavimento zero (sociale in più e campagne).
    Senza USA_CRISI vale la formula della manche 1, che con la cassa negativa conta il debito due volte: resta
    così perché il replay fedele della manche 1 deve dare le stesse decisioni."""
    if interruttore(ctx, "USA_CRISI"):
        return spendibile(obs, ctx, rosso=rosso)
    cer = come_dict(obs.get("cer"))
    cassa_eur = numero(cer.get("cash_cents"), -math.inf) / 100
    debito_eur = numero(cer.get("debt_cents")) / 100
    fido_eur = numero(limite(obs, "fido_eur", FIDO_SE_MANCA_EUR))
    return cassa_eur - debito_eur + fido_eur - RISERVA_CASSA_EUR
