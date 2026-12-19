"""Cartelle del progetto, indipendenti da dove sta il modulo che le usa."""
from pathlib import Path

RADICE = Path(__file__).resolve().parent.parent   # cartella del repo (dove stanno agente.py e .env)
REGISTRAZIONI = RADICE / "registrazioni"
