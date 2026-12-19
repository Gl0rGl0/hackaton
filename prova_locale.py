"""Rigioca la strategia sulle osservazioni salvate, senza arena.

    .venv/bin/python prova_locale.py                       # ultima manche registrata
    .venv/bin/python prova_locale.py registrazioni/<id>   # una manche precisa
    .venv/bin/python prova_locale.py --gemini              # anche con Gemini (servono le credenziali)
"""
from __future__ import annotations

import asyncio
import json
import sys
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


async def main() -> None:
    args = [a for a in sys.argv[1:] if a != "--gemini"]
    gemini = "--gemini" in sys.argv
    cartella = cartella_da_usare(args)
    print(f"manche: {cartella}")
    for f in sorted(cartella.glob("tick_*.json")):
        obs = json.loads(f.read_text())
        d = strategia.decide(obs)
        if gemini:
            from gestore_cer.consulta import proponi
            try:
                p = await proponi(obs, 30)
                print(f"  gemini: {p.get('motivazione')}")
                d = strategia.applica_proposta(d, p)
            except Exception as e:  # noqa: BLE001
                print(f"  gemini fallito: {e!r}")
        note: list[str] = []
        d = sicurezza.valida(d, obs, note)
        cassa = sicurezza.numero(obs.get("cer", {}).get("cash_cents"), -1e12) / 100
        print(f"{f.stem}  cassa {cassa:9.2f} €  prelievo giorno {d['listino']['non_impresa']['prelievo'][2]:.3f}"
              f"  offerte {len(d['offerte'])}  campagne {len(d['campagne'])}  sociale {d['sociale_eur']:.2f}")
        for n in note:
            print(f"  corretto: {n}")


if __name__ == "__main__":
    asyncio.run(main())
