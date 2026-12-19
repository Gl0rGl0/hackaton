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
    return config.Config(**{f.name: True for f in fields(config.Config) if f.name.startswith("USA_") and f.name != "USA_CONDIVISIONE"})


def scenari(cartella, cfg: config.Config) -> list[lc.Scenario]:
    P = lc.partita(cartella)
    out = [lc.Scenario("base")]
    for nome, mesi in STAGIONI.items():
        out.append(lc.Scenario(f"acconto_-35%_{nome}", acconto_fattore={m: ACCONTO_CRISI for m in mesi}))
    tx = P.ticks[int(len(P.ticks) * FRAZIONE_USCITA)]
    contributi = lc.contributo_condivisa(P, tx - 1)
    migliori = sorted(contributi, key=contributi.get, reverse=True)[:N_AZIENDE]
    out.append(lc.Scenario(f"uscita_{N_AZIENDE}_aziende_dal_turno_{tx}", uscite={m: tx for m in migliori}))
    out.append(lc.Scenario("tutte_offerte_accettate", tutte_accettate=True))
    try:
        mese, gg = (int(x) for x in cfg.PONTE_FINO_AL.split("-")[:2])
        fino = date(P.anno, mese, gg)
    except ValueError:
        fino = None
    out.append(lc.Scenario("tutte_offerte_accettate_fino_al_ponte", tutte_accettate=True, accettate_fino_al=fino))
    return out


def esegui(cfg: config.Config, cartella=MANCHE_1, prove=PROVE_IN_ROSSO, verboso=True) -> list[dict]:
    righe = []

    def riga(nome, cart, sc):
        r = lc.ciclo_chiuso(cart, cfg, sc)
        ind = r["indicatori"]
        sim = r["simulazione"]
        x = {"partita": Path(cart).name, "scenario": nome, **ind,
             "sociale_eur": round(sim.get("sociale_totale_eur", 0.0), 2),
             "premi_eur": round(sim.get("premi_totali_stimati_eur", 0.0), 2),
             "uguali_alle_giocate": f"{r['uguali_alle_giocate']}/{r['turni']}", "tempo_max_s": round(r["tempo_max_s"], 2)}
        righe.append(x)
        if verboso:
            print(f"{x['partita']:15s} {nome:42s} min {ind['cassa_minima_eur']:9.0f} € (t {str(ind['turno_minimo']):>4s})"
                  f"  pavimento {'SOTTO' if ind['sotto_pavimento'] else 'ok   '}"
                  f"  metà fido {'SOTTO' if ind['sotto_meta_fido'] else 'ok   '}"
                  f"  fine anno {ind['cassa_fine_anno_eur']:9.0f} €  sociale {x['sociale_eur']:8.0f}  "
                  f"giocate {x['uguali_alle_giocate']}", flush=True)

    for sc in scenari(cartella, cfg):
        riga(sc.nome, cartella, sc)
    for cart in prove:
        riga("replay_prova_in_rosso", cart, lc.Scenario("replay"))
    return righe


def main(argv: list[str]) -> None:
    cartella = MANCHE_1
    for i, a in enumerate(argv):
        if "=" in a and not a.startswith("--"):
            k, v = a.split("=", 1)
            os.environ[k] = v
        if a == "--partita" and i + 1 < len(argv):
            cartella = Path(argv[i + 1])
    if "--spento" in argv:
        cfg = config.Config()
    elif "--tutto-acceso" in argv:
        cfg = tutto_acceso()
    else:
        cfg = config.carica()
    accesi = [f.name for f in fields(cfg) if f.name.startswith("USA_") and getattr(cfg, f.name)]
    print(f"interruttori accesi: {accesi or 'nessuno'}")
    righe = esegui(cfg, cartella)
    if "--json" in argv:
        print(json.dumps(righe, indent=1, default=str))


if __name__ == "__main__":
    main(sys.argv[1:])
