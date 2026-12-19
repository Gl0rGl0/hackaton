"""Registrazione della partita su disco (registrazioni/<match_id>/): osservazioni, decisioni, diari, ack ed
eventi, per il replay fedele e le analisi. Salvare non deve mai far perdere il turno: ogni errore va nel log."""
from __future__ import annotations

import json
import logging
import math
import subprocess
from pathlib import Path

from cer.percorsi import RADICE, REGISTRAZIONI

log = logging.getLogger("agente")


class Registro:
    """Scrive i file di una partita in cartella/<match_id>/<nome>."""

    def __init__(self, cartella: Path = REGISTRAZIONI):
        self.cartella = Path(cartella)

    def salva(self, match_id, nome: str, dati) -> None:
        try:
            cartella = self.cartella / str(match_id or "senza_match")
            cartella.mkdir(parents=True, exist_ok=True)
            (cartella / nome).write_text(json.dumps(dati, ensure_ascii=False))
        except Exception:  # noqa: BLE001  (salvare non deve mai far perdere il turno)
            log.exception("salvataggio fallito: %s", nome)


def versione_codice(cartella: Path = RADICE) -> str:
    """Commit del codice in gara, letto una volta all'avvio (solo lettura; "ignota" se git non risponde)."""
    try:
        r = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=cartella,
                           capture_output=True, text=True, timeout=5)
        return r.stdout.strip() or "ignota"
    except Exception:  # noqa: BLE001
        return "ignota"


def riduci(x, prof: int = 0):
    """Copia piccola e serializzabile in json di info/contesto per il diario (liste e testi accorciati)."""
    if prof > 5:
        return "..."
    if x is None or isinstance(x, (bool, int)):
        return x
    if isinstance(x, float):
        return round(x, 4) if math.isfinite(x) else None
    if isinstance(x, str):
        return x[:200]
    if isinstance(x, dict):
        return {str(k)[:60]: riduci(v, prof + 1) for k, v in list(x.items())[:60]}
    if isinstance(x, (list, tuple, set)):
        return [riduci(v, prof + 1) for v in list(x)[:30]]
    return repr(x)[:120]
