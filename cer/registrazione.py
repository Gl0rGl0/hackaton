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

# Cartella usata quando l'arena non ha ancora detto il match_id.
CARTELLA_SENZA_MATCH = "senza_match"
# Versione scritta nei diari quando git non risponde.
VERSIONE_IGNOTA = "ignota"
# Secondi concessi a git per dire il commit, all'avvio.
ATTESA_GIT_S = 5

# Limiti della copia ridotta che finisce nel diario (vedi `riduci`).
PROFONDITA_MAX = 5        # livelli di annidamento; più sotto resta il segnaposto "..."
CIFRE_DECIMALI = 4        # arrotondamento dei numeri con la virgola
TESTO_MAX = 200           # caratteri di un testo
CHIAVE_MAX = 60           # caratteri di una chiave di dizionario
VOCI_DICT_MAX = 60        # voci di un dizionario
ELEMENTI_LISTA_MAX = 30   # elementi di una lista, tupla o insieme
REPR_MAX = 120            # caratteri della descrizione di un oggetto di altro tipo


class Registro:
    """Scrive i file di una partita in cartella/<match_id>/<nome>."""

    def __init__(self, cartella: Path = REGISTRAZIONI):
        self.cartella = Path(cartella)

    def salva(self, match_id, nome: str, dati) -> None:
        """Scrive `dati` in json nel file `nome` della partita; un errore finisce nel log e basta."""
        try:
            cartella = self.cartella / str(match_id or CARTELLA_SENZA_MATCH)
            cartella.mkdir(parents=True, exist_ok=True)
            (cartella / nome).write_text(json.dumps(dati, ensure_ascii=False))
        except Exception:  # noqa: BLE001  (salvare non deve mai far perdere il turno)
            log.exception("salvataggio fallito: %s", nome)


def versione_codice(cartella: Path = RADICE) -> str:
    """Commit del codice in gara, letto una volta all'avvio (solo lettura; "ignota" se git non risponde)."""
    try:
        risposta = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=cartella,
                                  capture_output=True, text=True, timeout=ATTESA_GIT_S)
        return risposta.stdout.strip() or VERSIONE_IGNOTA
    except Exception:  # noqa: BLE001
        return VERSIONE_IGNOTA


def riduci(valore, profondita: int = 0):
    """Copia piccola e serializzabile in json di info/contesto per il diario (liste e testi accorciati).

    `profondita` dice a che livello si trova `valore` nella struttura di partenza: oltre PROFONDITA_MAX la copia si
    ferma. I numeri non finiti diventano None, gli oggetti di altro tipo la loro descrizione accorciata."""
    if profondita > PROFONDITA_MAX:
        return "..."
    if valore is None or isinstance(valore, (bool, int)):
        return valore
    if isinstance(valore, float):
        return round(valore, CIFRE_DECIMALI) if math.isfinite(valore) else None
    if isinstance(valore, str):
        return valore[:TESTO_MAX]
    if isinstance(valore, dict):
        prime_voci = list(valore.items())[:VOCI_DICT_MAX]
        return {str(chiave)[:CHIAVE_MAX]: riduci(contenuto, profondita + 1) for chiave, contenuto in prime_voci}
    if isinstance(valore, (list, tuple, set)):
        primi_elementi = list(valore)[:ELEMENTI_LISTA_MAX]
        return [riduci(elemento, profondita + 1) for elemento in primi_elementi]
    return repr(valore)[:REPR_MAX]
