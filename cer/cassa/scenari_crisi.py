"""Scenari di crisi sul conto di cassa a ciclo chiuso (pacchetto F, piano manche 2 sezioni 5 e 8B).

    .venv/bin/python -m cer.cassa.scenari_crisi                          # interruttori da os.environ (default spenti)
    USA_CRISI=1 USA_SOCIALE=1 .venv/bin/python -m cer.cassa.scenari_crisi
    .venv/bin/python -m cer.cassa.scenari_crisi USA_CRISI=1 PONTE_FIDO_INIZIO_EUR=2500 --partita registrazioni/<id>
    .venv/bin/python -m cer.cassa.scenari_crisi --spento | --tutto-acceso | --json

Scenari (sulla manche 1, o sulla partita data con --partita):
  acconto −35% per due mesi di fila in inverno, estate e autunno; uscita delle 5 aziende migliori (per condivisa
  persa) a metà partita; tutte le offerte accettate (tutto l'anno e solo fino a PONTE_FINO_AL); più il replay delle
  due prove sandbox finite in rosso. Per ognuno: cassa minima, sotto il pavimento?, sotto metà del fido?, cassa a
  fine anno (dopo i saldi stimati). La strategia rigioca ogni turno vedendo la cassa simulata (ciclo chiuso).
"""
from __future__ import annotations

import json
import os
import sys
from dataclasses import fields
from datetime import date
from pathlib import Path

from cer import config
from cer.cassa import libro_cassa as lc
from cer.percorsi import REGISTRAZIONI

MANCHE_1 = REGISTRAZIONI / "m261219-89cb5b"
PROVE_IN_ROSSO = [REGISTRAZIONI / "m261219-ec47e3", REGISTRAZIONI / "m261219-373c76"]
# stagioni come mesi di calendario (da 0): due mesi di fila
STAGIONI = {"inverno": (0, 1), "estate": (5, 6), "autunno": (8, 9)}
ACCONTO_CRISI = 0.65      # acconto −35%
N_AZIENDE = 5
FRAZIONE_USCITA = 0.5     # le aziende escono a metà della partita


def tutto_acceso() -> config.Config:
    """Configurazione con tutti gli interruttori `USA_*` accesi e gli altri valori predefiniti."""
    interruttori = {campo.name: True for campo in fields(config.Config) if campo.name.startswith("USA_")}
    return config.Config(**interruttori)


def _fine_del_ponte(cfg: config.Config, anno: int) -> date | None:
    """Il giorno `PONTE_FINO_AL` (mese-giorno) nell'anno della partita; None se non si legge."""
    try:
        mese, giorno = (int(parte) for parte in cfg.PONTE_FINO_AL.split("-")[:2])
        return date(anno, mese, giorno)
    except ValueError:
        return None


def scenari(cartella, cfg: config.Config) -> list[lc.Scenario]:
    """Gli scenari di crisi per una partita: base, acconto ridotto in ogni stagione, uscita delle aziende che
    portano più condivisa, tutte le offerte accettate (tutto l'anno e solo fino alla fine del ponte)."""
    registrata = lc.partita(cartella)
    elenco = [lc.Scenario("base")]
    for stagione, mesi in STAGIONI.items():
        elenco.append(lc.Scenario(f"acconto_-35%_{stagione}", acconto_fattore={mese: ACCONTO_CRISI for mese in mesi}))
    tick_uscita = registrata.ticks[int(len(registrata.ticks) * FRAZIONE_USCITA)]
    # le aziende migliori si scelgono sul periodo appena prima dell'uscita
    contributi = lc.contributo_condivisa(registrata, tick_uscita - 1)
    migliori = sorted(contributi, key=contributi.get, reverse=True)[:N_AZIENDE]
    elenco.append(lc.Scenario(f"uscita_{N_AZIENDE}_aziende_dal_turno_{tick_uscita}",
                              uscite={id_azienda: tick_uscita for id_azienda in migliori}))
    elenco.append(lc.Scenario("tutte_offerte_accettate", tutte_accettate=True))
    elenco.append(lc.Scenario("tutte_offerte_accettate_fino_al_ponte", tutte_accettate=True,
                              accettate_fino_al=_fine_del_ponte(cfg, registrata.anno)))
    return elenco


def _riga(cfg: config.Config, nome_scenario: str, cartella, scenario: lc.Scenario) -> dict:
    """Rigioca la partita a ciclo chiuso nello scenario e ne riassume l'esito in una riga della tabella."""
    esito = lc.ciclo_chiuso(cartella, cfg, scenario)
    simulazione = esito["simulazione"]
    return {"partita": Path(cartella).name, "scenario": nome_scenario, **esito["indicatori"],
            "sociale_eur": round(simulazione.get("sociale_totale_eur", 0.0), 2),
            "premi_eur": round(simulazione.get("premi_totali_stimati_eur", 0.0), 2),
            "uguali_alle_giocate": f"{esito['uguali_alle_giocate']}/{esito['turni']}",
            "tempo_max_s": round(esito["tempo_max_s"], 2)}


def _stampa(riga: dict) -> None:
    print(f"{riga['partita']:15s} {riga['scenario']:42s} min {riga['cassa_minima_eur']:9.0f} €"
          f" (t {str(riga['turno_minimo']):>4s})"
          f"  pavimento {'SOTTO' if riga['sotto_pavimento'] else 'ok   '}"
          f"  metà fido {'SOTTO' if riga['sotto_meta_fido'] else 'ok   '}"
          f"  fine anno {riga['cassa_fine_anno_eur']:9.0f} €  sociale {riga['sociale_eur']:8.0f}  "
          f"giocate {riga['uguali_alle_giocate']}", flush=True)


def esegui(cfg: config.Config, cartella=MANCHE_1, prove=PROVE_IN_ROSSO, verboso=True) -> list[dict]:
    """Rigioca a ciclo chiuso ogni scenario di `cartella` e, senza scenario, le `prove` finite in rosso.
    Ritorna una riga per ognuno (indicatori, sociale, premi, decisioni uguali alle giocate, tempo massimo di
    un turno); con `verboso` le stampa man mano."""
    righe = []

    def aggiungi(nome_scenario: str, cartella_partita, scenario: lc.Scenario) -> None:
        riga = _riga(cfg, nome_scenario, cartella_partita, scenario)
        righe.append(riga)
        if verboso:
            _stampa(riga)

    for scenario in scenari(cartella, cfg):
        aggiungi(scenario.nome, cartella, scenario)
    for cartella_prova in prove:
        aggiungi("replay_prova_in_rosso", cartella_prova, lc.Scenario("replay"))
    return righe


def main(argv: list[str]) -> None:
    """Riga di comando: `NOME=valore` imposta una variabile d'ambiente (letta poi da `config.carica`),
    `--partita <cartella>` sceglie la partita, `--spento` e `--tutto-acceso` scelgono la configurazione senza
    passare dall'ambiente, `--json` stampa anche le righe in JSON."""
    cartella = MANCHE_1
    for posizione, argomento in enumerate(argv):
        if "=" in argomento and not argomento.startswith("--"):
            nome, valore = argomento.split("=", 1)
            os.environ[nome] = valore
        if argomento == "--partita" and posizione + 1 < len(argv):
            cartella = Path(argv[posizione + 1])
    if "--spento" in argv:
        cfg = config.Config()
    elif "--tutto-acceso" in argv:
        cfg = tutto_acceso()
    else:
        cfg = config.carica()
    accesi = [campo.name for campo in fields(cfg) if campo.name.startswith("USA_") and getattr(cfg, campo.name)]
    print(f"interruttori accesi: {accesi or 'nessuno'}")
    righe = esegui(cfg, cartella)
    if "--json" in argv:
        print(json.dumps(righe, indent=1, default=str))


if __name__ == "__main__":
    main(sys.argv[1:])
