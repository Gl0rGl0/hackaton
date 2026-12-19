"""Verifica di equivalenza per i refactoring: le decisioni (e i diari) di due versioni del codice devono essere
identiche byte per byte su tutte le partite registrate e sulle fixture sintetiche.

    .venv/bin/python strumenti/equivalenza.py impronta <albero> <cartella_uscita>
    .venv/bin/python strumenti/equivalenza.py confronta <uscita_prima> <uscita_dopo>

Per ogni partita in registrazioni/ e per tre configurazioni degli interruttori (tutti spenti, tutti accesi come
nel .env di gara, misti) gira due percorsi, ognuno in un processo a sé: il replay fedele di prova_locale (con i
parametri Gemini dei diari) e l'Agente completo di cer/turno.py (contesto, strategia, sicurezza, diario; senza
Gemini e senza scrivere file). Poi le fixture di tests/harness. Ogni decisione passa anche dal validatore severo.
Nessuna rete, nessuna arena. Per confrontare con un commit vecchio: `git worktree add /tmp/prima <commit>`.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

USA = ["USA_APERTURA", "USA_FURTO", "USA_CRISI", "USA_SOCIALE", "USA_CAMPAGNE", "USA_STORIA", "USA_METEO",
       "USA_LETTURA", "USA_PULIZIA", "USA_ANTITRAPPOLA"]
CONFIG = {"spento": [], "acceso": USA,
          "misto": ["USA_APERTURA", "USA_FURTO", "USA_CRISI", "USA_SOCIALE", "USA_STORIA", "USA_METEO", "USA_LETTURA"]}
STORIA_SINTETICA = Path("registrazioni") / "prova_sintetica" / "storia.json"


def _uno(albero: Path, modo: str, cfg: str, reg: str, uscita: Path) -> None:
    """Un lavoro, nel suo processo: importa il codice di `albero` con gli interruttori di `cfg`."""
    for k in USA:
        os.environ[k] = "1" if k in CONFIG[cfg] else "0"
    os.environ["USA_GEMINI"] = "0"
    os.chdir(albero)
    sys.path[:0] = [str(albero), str(albero / "tests" / "harness")]
    from validatore import valida as severo
    r = {"decisioni": [], "diari": [], "severo": []}

    def controlla(d, obs, chi):
        e = severo(d, obs) if d is not None else ["nessuna decisione"]
        if e:
            r["severo"].append([chi, e])

    if modo == "replay":
        import prova_locale
        cart = albero / "registrazioni" / reg
        rep = prova_locale.replay_fedele(cart, spento=(cfg == "spento"), verboso=False)
        for f, d in zip(sorted(cart.glob("tick_*.json")), rep["decisioni"]):
            r["decisioni"].append(json.dumps(d, ensure_ascii=False))
            controlla(d, json.loads(f.read_text()), f.stem)
        r["uguali_registrate"] = [rep["uguali"], rep["totale"]]
    else:
        catturati = []

        class Client:
            match_start = None

            def add_usage(self, *a, **k):
                pass

        class Registro:
            def salva(self, match_id, nome, dati):
                catturati.append((nome, json.loads(json.dumps(dati, ensure_ascii=False))))

        from cer.turno import Agente
        agente = Agente(client=Client(), usa_gemini=False, registro=Registro())
        if modo == "agente":
            cart = albero / "registrazioni" / reg
            ms = cart / "match_start.json"
            agente.client.match_start = json.loads(ms.read_text()) if ms.exists() else None
            osservazioni = [(f.stem, json.loads(f.read_text())) for f in sorted(cart.glob("tick_*.json"))]
        else:
            from fixtures import scenari
            osservazioni = [(f"fixture_{i}", o) for i, o in enumerate(scenari())]
        for nome, obs in osservazioni:
            catturati.clear()
            originale = json.loads(json.dumps(obs))
            d = asyncio.run(agente.decide(obs))
            r["decisioni"].append(json.dumps(d, ensure_ascii=False))
            for n, dati in catturati:
                if n.startswith("diario"):
                    dati.pop("versione", None)  # commit del codice: cambia per forza
                    r["diari"].append(json.dumps(dati, ensure_ascii=False))
            controlla(d, originale, nome)
        if modo == "fixtures":
            from cer.sicurezza import decisione_riserva
            for nome, obs in osservazioni:
                d = decisione_riserva(json.loads(json.dumps(obs)))
                r["decisioni"].append(json.dumps(d, ensure_ascii=False))
                controlla(d, obs, "riserva_" + nome)
    uscita.write_text(json.dumps(r, ensure_ascii=False, indent=0))


def impronta(albero: Path, uscita: Path) -> int:
    albero, uscita = albero.resolve(), uscita.resolve()
    uscita.mkdir(parents=True, exist_ok=True)
    partite = sorted(p.name for p in (albero / "registrazioni").iterdir()
                     if p.is_dir() and any(p.glob("tick_*.json")))
    lavori = [(m, c, r) for c in CONFIG for r in partite for m in ("replay", "agente")]

    def gira(lavoro):
        m, c, r = lavoro
        out = uscita / f"{m}_{c}_{r}.json"
        p = subprocess.run([sys.executable, __file__, "_uno", str(albero), m, c, r, str(out)],
                           capture_output=True, text=True)
        return lavoro, p.returncode, p.stderr[-2000:]

    falliti = 0
    with ThreadPoolExecutor(max_workers=os.cpu_count() or 4) as ex:
        for (m, c, r), rc, err in ex.map(gira, lavori):
            if rc:
                falliti += 1
                print(f"FALLITO {m} {c} {r}\n{err}")
    # fixture in sequenza: la storia della partita sintetica si scrive su disco, la si ripristina dopo
    storia = albero / STORIA_SINTETICA
    salvata = storia.read_bytes() if storia.exists() else None
    for c in CONFIG:
        if salvata is not None:
            storia.write_bytes(salvata)
        elif storia.exists():
            storia.unlink()
        lavoro, rc, err = gira(("fixtures", c, "-"))
        if rc:
            falliti += 1
            print(f"FALLITO fixtures {c}\n{err}")
    if salvata is not None:
        storia.write_bytes(salvata)
    elif storia.exists():
        storia.unlink()
    print(f"{len(lavori) + len(CONFIG)} lavori in {uscita}, falliti {falliti}")
    return 1 if falliti else 0


def confronta(a: Path, b: Path) -> int:
    fa = sorted(p.name for p in a.glob("*.json"))
    fb = sorted(p.name for p in b.glob("*.json"))
    if fa != fb:
        print("file diversi:", sorted(set(fa) ^ set(fb)))
        return 1
    diversi = n_dec = n_diari = severi = 0
    for n in fa:
        ra, rb = json.loads((a / n).read_text()), json.loads((b / n).read_text())
        severi += len(rb["severo"])
        for e in rb["severo"][:3]:
            print(f"SEVERO {n} {e}")
        for k in ("decisioni", "diari"):
            if ra[k] != rb[k]:
                diversi += 1
                i = next((i for i, (x, y) in enumerate(zip(ra[k], rb[k])) if x != y), min(len(ra[k]), len(rb[k])))
                print(f"DIVERSO {n} {k}[{i}]")
        n_dec += len(ra["decisioni"])
        n_diari += len(ra["diari"])
    print(f"file {len(fa)}, decisioni {n_dec}, diari {n_diari}, file diversi {diversi}, errori severi {severi}")
    return 1 if diversi or severi else 0


if __name__ == "__main__":
    args = sys.argv[1:]
    if args[:1] == ["_uno"]:
        _uno(Path(args[1]), args[2], args[3], args[4], Path(args[5]))
    elif args[:1] == ["impronta"] and len(args) == 3:
        sys.exit(impronta(Path(args[1]), Path(args[2])))
    elif args[:1] == ["confronta"] and len(args) == 3:
        sys.exit(confronta(Path(args[1]), Path(args[2])))
    else:
        sys.exit(__doc__)
