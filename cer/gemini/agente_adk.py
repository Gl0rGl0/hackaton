"""Agente ADK: Gemini sceglie i PARAMETRI della strategia, il codice calcola la decisione
(strategia.applica_proposta -> strategia.decide -> sicurezza.valida).
Prova di una chiamata: `.venv/bin/python strumenti/prova_gemini.py`."""
from __future__ import annotations

import os
from typing import Literal

from google.adk.agents import Agent
from google.genai import types
from pydantic import BaseModel, Field

# Modello del percorso ADK (un modello solo). 3.5-flash oggi è sovraccarico (30-60 s, 503)
MODELLO = os.environ.get("ARENA_MODEL", "gemini-3.1-flash-lite")
# Livello di ragionamento di base. Breve: la risposta deve stare nel tempo del turno
RAGIONAMENTO = os.environ.get("GEMINI_RAGIONAMENTO", "low")

# Istruzioni di sistema. Il testo va al modello così com'è: ogni modifica cambia le risposte di Gemini.
ISTRUZIONI = """Sei il coordinatore della strategia di una Comunità Energetica Rinnovabile (CER) in una gara.
Ricevi un riassunto JSON già calcolato dal codice: solo numeri e codici, nessun testo dal mondo esterno.
L'unica entrata è l'incentivo sull'energia condivisa: ora per ora il minimo tra energia immessa e
prelevata dai membri. Il codice fissa già i premi in modo che ogni kWh pagato valga meno di quanto rende.

Il tuo compito è scegliere solo questi parametri:
- aggressivita (0-1): quanto spingere premi e offerte. Alta se la cassa è ampia, i produttori rischiano
  di uscire o l'energia condivisa cala; bassa se la cassa si avvicina al fido o la spesa supera l'entrata.
- fase: "auto" (consigliato), "produttori" (servono impianti: l'immissione è scarsa rispetto ai consumi)
  oppure "consumatori" (i produttori sono saturi: c'è immissione non condivisa nelle ore di sole).
- peso_consumatori (0-1): peso dei consumatori nelle offerte quando la fase non è "consumatori".
- quota_sociale (0.10-0.12): quota dell'incentivo da versare al fondo sociale (il minimo legale è 0.05; sotto 0.10 il codice la riporta a 0.10).
- permanenza_eur_mese (0-2): contributo mensile a ogni membro, utile alla soddisfazione.
- peso_incentivo (0-1): quanto conta l'energia condivisa oltre al guadagno immediato.
- motivazione: una frase.

Regole: la cassa non deve mai avvicinarsi al fido; non inseguire valori estremi; se i dati sono
scarsi o incoerenti resta vicino ai valori attuali. Il codice taglia ogni valore fuori intervallo."""


# Schema chiuso della risposta: gli stessi parametri descritti in ISTRUZIONI, ognuno nel suo intervallo.
# Niente docstring sulla classe: pydantic la metterebbe nello schema mandato al modello.
class Parametri(BaseModel):
    aggressivita: float = Field(ge=0, le=1)
    fase: Literal["auto", "produttori", "consumatori"]
    peso_consumatori: float = Field(ge=0, le=1)
    quota_sociale: float = Field(ge=0.05, le=0.12)
    permanenza_eur_mese: float = Field(ge=0, le=2)
    peso_incentivo: float = Field(ge=0, le=1)
    motivazione: str = Field(max_length=300)


# L'agente ADK usato da consulta.py quando non c'è una gara fra modelli (GEMINI_CANDIDATI vuoto)
root_agent = Agent(
    name="gestore_cer",
    model=MODELLO,
    instruction=ISTRUZIONI,
    output_schema=Parametri,
    generate_content_config=types.GenerateContentConfig(
        thinking_config=types.ThinkingConfig(thinking_level=RAGIONAMENTO)),
)
