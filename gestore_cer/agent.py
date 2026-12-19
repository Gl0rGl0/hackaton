"""Agente ADK: Gemini propone, il codice decide (strategia.applica_proposta + sicurezza.valida).
Prova interattiva: dalla cartella del repo, `adk web`."""
from __future__ import annotations

import os

from google.adk.agents import Agent
from pydantic import BaseModel, Field

MODELLO = os.environ.get("ARENA_MODEL", "gemini-3.5-flash")

ISTRUZIONI = """Sei il consulente del gestore di una Comunità Energetica Rinnovabile (CER).
Ricevi un riassunto JSON del turno con soli numeri e codici. L'unica entrata della CER è l'incentivo
sull'energia condivisa, cioè ora per ora il minimo tra energia immessa e prelevata dai membri.

Proponi:
- prelievo_giorno_eur_kwh (0-0.05): premio alle famiglie per i kWh prelevati tra le 8 e le 16, sposta i consumi sulle ore di sole.
- immissione_sera_eur_kwh (0-0.05): premio per i kWh immessi tra le 16 e le 24, ha senso solo se ci sono batterie.
- offerte: al massimo 3 candidati, con id preso dal riassunto e bonus tra 20 e 80 €, scegliendo quelli che fanno crescere di più l'energia condivisa.
- sociale_extra_eur (0-200): versamento al fondo sociale oltre il minimo già previsto.
- motivazione: una frase.

Tieni la cassa lontana dal fido e i premi proporzionati all'energia realmente scambiata.
Il codice controlla e taglia ogni valore fuori dai limiti."""


class Offerta(BaseModel):
    candidate_id: str
    bonus_eur: float


class Proposta(BaseModel):
    prelievo_giorno_eur_kwh: float = Field(description="€/kWh, fasce 8-16, famiglie")
    immissione_sera_eur_kwh: float = Field(description="€/kWh, fasce 16-24, famiglie")
    offerte: list[Offerta]
    sociale_extra_eur: float
    motivazione: str


root_agent = Agent(
    name="gestore_cer",
    model=MODELLO,
    instruction=ISTRUZIONI,
    output_schema=Proposta,
)
