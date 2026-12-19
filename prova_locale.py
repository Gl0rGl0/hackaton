"""Rigioca la strategia sulle osservazioni salvate, senza arena e senza Gemini (salvo --gemini).

    .venv/bin/python prova_locale.py                       # ultima manche registrata
    .venv/bin/python prova_locale.py registrazioni/<id>   # una manche precisa
    .venv/bin/python prova_locale.py --finto-gemini        # parametri casuali al posto di Gemini (prova del flusso)
    .venv/bin/python prova_locale.py --gemini              # anche con Gemini vero (servono le credenziali)
    .venv/bin/python prova_locale.py --fedele registrazioni/<id>   # replay fedele: ricalcola ogni decisione
                                                           # con i parametri Gemini del diario e la confronta
                                                           # con decisione_XXX.json (interruttori da .env/os.environ)
    .venv/bin/python prova_locale.py --fedele --spento <cartella>  # come sopra, con tutti gli interruttori spenti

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

from cer import comuni  # noqa: E402
from cer import sicurezza  # noqa: E402
from cer import strategia  # noqa: E402


def cartella_da_usare(args: list[str]) -> Path:
    if args:
        return Path(args[0])
    manche = [p for p in (Path(__file__).parent / "registrazioni").glob("*") if p.is_dir()]
    if not manche:
        sys.exit("nessuna registrazione: fai prima girare agente.py in una partita")
    return max(manche, key=lambda p: p.stat().st_mtime)


def fmt(v: list[float]) -> str:
    return "[" + " ".join(f"{x:.3f}" for x in v) + "]"


def _confronta(a, b, percorso="") -> list[str]:
    """Differenze fra due decisioni (al centesimo di centesimo sui numeri)."""
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for k in sorted(set(a) | set(b)):
            out += _confronta(a.get(k), b.get(k), f"{percorso}.{k}")
        return out
    if isinstance(a, list) and isinstance(b, list):
        if len(a) != len(b):
            return [f"{percorso}: lunghezza {len(a)} != {len(b)}"]
        out = []
        for i, (x, y) in enumerate(zip(a, b)):
            out += _confronta(x, y, f"{percorso}[{i}]")
        return out
    if isinstance(a, (int, float)) and isinstance(b, (int, float)) and not isinstance(a, bool):
        return [] if abs(a - b) <= 1e-6 else [f"{percorso}: {a} != {b}"]
    return [] if a == b else [f"{percorso}: {a!r} != {b!r}"]


def replay_fedele(cartella: Path, spento: bool = False, verboso: bool = True, ctx_fn=None) -> dict:
    """Rigioca la manche come in gara: osservazioni registrate (con il listino giocato allora), parametri Gemini
    presi dal diario (anche nei turni di riuso), sicurezza.valida, poi confronto con decisione_XXX.json.
    Con spento=True ogni interruttore di config è spento: deve tornare 25/25 sulla manche 1.
    ctx_fn(obs, match_start) -> ctx permette di provare il contesto della manche 2 (default: contesto.prepara
    con gli interruttori di config). Ritorna {"uguali", "totale", "differenze", "decisioni", "tempi"}."""
    from cer import config
    from cer import contesto
    strategia._memoria.clear()
    contesto.azzera()
    cfg = config.Config() if spento else config.ricarica()
    ms_file = cartella / "match_start.json"
    match_start = json.loads(ms_file.read_text()) if ms_file.exists() else None
    ultimi_par = None
    uguali, totale, differenze, decisioni, tempi = 0, 0, {}, [], []
    for f in sorted(cartella.glob("tick_*.json")):
        tick = f.stem.split("_")[1]
        obs = json.loads(f.read_text())
        diario_f = cartella / f"diario_{tick}.json"
        diario = json.loads(diario_f.read_text()) if diario_f.exists() else {}
        t0 = time.time()
        ctx = ctx_fn(obs, match_start) if ctx_fn else contesto.prepara(obs, match_start, cfg)
        d = strategia.decide(obs, None, ctx)
        if isinstance(diario.get("gemini"), dict):
            ultimi_par = diario["gemini"]
        if ultimi_par is not None and (diario.get("gemini") or diario.get("gemini_errore") or diario.get("gemini_saltato")):
            d = strategia.applica_proposta(d, ultimi_par)
        d = sicurezza.valida(d, obs, [], ctx)
        contesto.dopo_decisione(obs, d, ctx)
        tempi.append(time.time() - t0)
        decisioni.append(d)
        dec_f = cartella / f"decisione_{tick}.json"
        if not dec_f.exists():
            continue
        totale += 1
        diff = _confronta(json.loads(dec_f.read_text()), d)
        if diff:
            differenze[int(tick)] = diff
            if verboso:
                print(f"turno {tick}: DIVERSO ({len(diff)}) {diff[:4]}")
        else:
            uguali += 1
    if verboso:
        print(f"{cartella.name}: {uguali}/{totale} decisioni identiche, tempo max {max(tempi or [0]):.2f}s")
    return {"uguali": uguali, "totale": totale, "differenze": differenze, "decisioni": decisioni, "tempi": tempi}


async def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if "--fedele" in sys.argv:
        r = replay_fedele(cartella_da_usare(args), spento="--spento" in sys.argv)
        sys.exit(0 if r["uguali"] == r["totale"] else 1)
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
                    from cer.gemini.consulta import proponi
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
        cassa = comuni.numero(obs.get("cer", {}).get("cash_cents"), -1e12) / 100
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
