"""Misura la latenza reale di Gemini per livello di ragionamento, sui candidati di GEMINI_CANDIDATI.
Solo Gemini, nessun contatto con l'arena. Prompt = riassunto vero di un turno della manche 1.
Uso: .venv/bin/python strumenti/misura_gemini.py [ripetizioni] [livelli] [turni]   (es. 6 low,medium,high 0,5,12)
"""
import asyncio
import json
import statistics
import sys
import time
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
from dotenv import load_dotenv  # noqa: E402

load_dotenv(REPO / ".env")

from google.genai import types  # noqa: E402

from cer import strategia  # noqa: E402
from cer.gemini.agente_adk import ISTRUZIONI, Parametri  # noqa: E402
from cer.gemini.consulta import riassumi  # noqa: E402
from cer.gemini.gara import _cliente, candidati  # noqa: E402

RIP = int(sys.argv[1]) if len(sys.argv) > 1 else 5
LIVELLI = (sys.argv[2] if len(sys.argv) > 2 else "low,medium,high").split(",")
TURNI = [int(t) for t in (sys.argv[3] if len(sys.argv) > 3 else "0,5,12").split(",")]
MATCH = REPO / "registrazioni" / "m261219-89cb5b"
OUT = REPO / "misure_gemini.jsonl"


def prompt(tick: int) -> str:
    obs = json.loads((MATCH / f"tick_{tick:03d}.json").read_text())
    strategia.decide(obs)
    return json.dumps(riassumi(obs), ensure_ascii=False)


def config(livello: str) -> types.GenerateContentConfig:
    return types.GenerateContentConfig(
        system_instruction=ISTRUZIONI, response_mime_type="application/json", response_schema=Parametri,
        thinking_config=types.ThinkingConfig(thinking_level=livello), max_output_tokens=16384)


async def una(c, testo, livello, giro, tick):
    t0 = time.monotonic()
    rec = {"cand": c.nome, "modello": c.modello, "livello": livello, "giro": giro, "tick": tick}
    try:
        r = await asyncio.wait_for(
            _cliente(c).aio.models.generate_content(model=c.modello, contents=testo, config=config(livello)), 60)
        rec["s"] = round(time.monotonic() - t0, 2)
        um = r.usage_metadata
        rec["pensiero"] = getattr(um, "thoughts_token_count", None)
        rec["out"] = um.candidates_token_count
        rec["in"] = um.prompt_token_count
        g = json.loads(r.text or "")
        rec["ok"] = isinstance(g, dict) and "aggressivita" in g
        rec["aggr"] = g.get("aggressivita")
        rec["quota"] = g.get("quota_sociale")
    except Exception as e:  # noqa: BLE001
        rec["s"] = round(time.monotonic() - t0, 2)
        rec["ok"] = False
        rec["err"] = repr(e)[:160]
    with OUT.open("a") as f:
        f.write(json.dumps(rec) + "\n")
    print(json.dumps(rec), flush=True)
    return rec


async def main():
    lista = candidati()
    print("candidati:", [(c.nome, c.modello) for c in lista], flush=True)
    testi = {t: prompt(t) for t in TURNI}
    giro = 0
    for rip in range(RIP):
        for livello in LIVELLI:
            tick = TURNI[rip % len(TURNI)]
            # come in gara: tutti i candidati insieme sullo stesso livello
            await asyncio.gather(*(una(c, testi[tick], livello, giro, tick) for c in lista))
            giro += 1


asyncio.run(main())

righe = [json.loads(x) for x in OUT.read_text().splitlines()]
print("\ncand  livello  n  ok  mediana  p90  max  pensiero_med")
gruppi = {}
for r in righe:
    gruppi.setdefault((r["cand"], r["modello"], r["livello"]), []).append(r)
for (c, m, lv), rs in sorted(gruppi.items()):
    s = sorted(r["s"] for r in rs if r["ok"])
    p = [r["pensiero"] or 0 for r in rs if r["ok"]]
    if s:
        p90 = s[min(len(s) - 1, int(round(0.9 * (len(s) - 1))))]
        print(f"{c:5} {m:24} {lv:7} {len(rs):2} {len(s):2} {statistics.median(s):6.1f} {p90:5.1f} {s[-1]:5.1f} {statistics.median(p):6.0f}")
    else:
        print(f"{c:5} {m:24} {lv:7} {len(rs):2}  0  errori: {rs[0].get('err')}")
