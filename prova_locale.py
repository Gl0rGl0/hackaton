"""Rigioca la strategia sulle osservazioni salvate, senza arena e senza Gemini (salvo --gemini).

    .venv/bin/python prova_locale.py                       # ultima manche registrata
    .venv/bin/python prova_locale.py registrazioni/<id>   # una manche precisa
    .venv/bin/python prova_locale.py --finto-gemini        # parametri casuali al posto di Gemini (prova del flusso)
    .venv/bin/python prova_locale.py --gemini              # anche con Gemini vero (servono le credenziali)

Nota: le osservazioni registrate contengono il listino giocato allora; qui viene sostituito con quello
deciso dalla nostra strategia al turno prima, così l'ammorbidimento del listino si comporta come in gara.
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

import sicurezza  # noqa: E402
import strategia  # noqa: E402


def cartella_da_usare(args: list[str]) -> Path:
    if args:
        return Path(args[0])
    manche = [p for p in (Path(__file__).parent / "registrazioni").glob("*") if p.is_dir()]
    if not manche:
        sys.exit("nessuna registrazione: fai prima girare agente.py in una partita")
    return max(manche, key=lambda p: p.stat().st_mtime)


def fmt(v: list[float]) -> str:
    return "[" + " ".join(f"{x:.3f}" for x in v) + "]"


async def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    gemini, finto = "--gemini" in sys.argv, "--finto-gemini" in sys.argv
    cartella = cartella_da_usare(args)
    print(f"manche: {cartella}")
    precedente = None
    for f in sorted(cartella.glob("tick_*.json")):
        obs = json.loads(f.read_text())
        if precedente is not None and isinstance(obs.get("cer"), dict):
            obs["cer"]["listino"] = precedente["listino"]
            obs["cer"]["permanenza"] = precedente["permanenza"]
        t0 = time.time()
        d = strategia.decide(obs)
        if gemini or finto:
            try:
                if gemini:
                    from gestore_cer.consulta import proponi
                    p = await proponi(obs, 30)
                else:
                    p = {"aggressivita": random.random(), "fase": random.choice(strategia.FASI),
                         "quota_sociale": random.uniform(0, 0.2), "motivazione": "prova"}
                print(f"  parametri proposti: {json.dumps(strategia.parametri(p))}")
                d = strategia.applica_proposta(d, p)
            except Exception as e:  # noqa: BLE001
                print(f"  gemini fallito, resta la strategia in codice: {e!r}")
        note: list[str] = []
        d = sicurezza.valida(d, obs, note)
        dt = time.time() - t0
        precedente = d
        info = strategia._memoria.get("info", {})
        cassa = sicurezza.numero(obs.get("cer", {}).get("cash_cents"), -1e12) / 100
        lst = d["listino"]
        print(f"{f.stem} ({dt:.2f}s) cassa {cassa:8.0f} €  tariffa {info.get('tariffa')}  fase2 {info.get('fase2')}"
              f"  k_imm {info.get('k_imm')}  a rischio {len(info.get('a_rischio', []))}")
        print(f"   immissione fam {fmt(lst['non_impresa']['immissione'])}  imprese {fmt(lst['impresa']['immissione'])}")
        print(f"   prelievo   fam {fmt(lst['non_impresa']['prelievo'])}  imprese {fmt(lst['impresa']['prelievo'])}")
        off = info.get("offerte", {})
        print(f"   spesa listino attesa {info.get('costo_listino')} € su entrata attesa {info.get('entrata_attesa')} €"
              f"  | offerte {len(d['offerte'])} ({off.get('metodo')}), bonus totale {sum(o['bonus_eur'] for o in d['offerte']):.0f} €"
              f"  | sociale {d['sociale_eur']:.2f}  permanenza {d['permanenza']['non_impresa_eur_mese']}")
        for n in note:
            print(f"   corretto: {n}")


if __name__ == "__main__":
    asyncio.run(main())
