"""Misura la latenza reale di Gemini per livello di ragionamento, sui candidati di GEMINI_CANDIDATI.
Solo Gemini, nessun contatto con l'arena. Prompt = riassunto vero di un turno della manche 1.
Uso: .venv/bin/python strumenti/misura_gemini.py [ripetizioni] [livelli] [turni]   (es. 6 low,medium,high 0,5,12)

Ogni chiamata aggiunge una riga a misure_gemini.jsonl (nella radice del repo); alla fine stampa, per candidato
e livello, mediana, p90 e massimo dei secondi su tutte le righe del file, comprese quelle dei lanci precedenti.
Da questi numeri viene la tabella LATENZE_P90 di cer/gemini/gara.py.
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

RIPETIZIONI = int(sys.argv[1]) if len(sys.argv) > 1 else 5
LIVELLI = (sys.argv[2] if len(sys.argv) > 2 else "low,medium,high").split(",")
TURNI = [int(turno) for turno in (sys.argv[3] if len(sys.argv) > 3 else "0,5,12").split(",")]
PARTITA = REPO / "registrazioni" / "m261219-89cb5b"   # la manche 1: da qui si prendono le osservazioni
FILE_MISURE = REPO / "misure_gemini.jsonl"

TEMPO_MASSIMO_S = 60            # oltre, la chiamata è contata come fallita
MAX_TOKEN = 16384               # token in uscita, ragionamento compreso (come il default di gara.py)
ERRORE_MAX_CARATTERI = 160
QUANTILE = 0.9                  # il p90 stampato nel riepilogo


def prompt(tick: int) -> str:
    """Il riassunto che Gemini riceverebbe in gara per quel turno della partita."""
    obs = json.loads((PARTITA / f"tick_{tick:03d}.json").read_text())
    strategia.decide(obs)
    return json.dumps(riassumi(obs), ensure_ascii=False)


def config(livello: str) -> types.GenerateContentConfig:
    """La stessa configurazione della gara, con il livello di ragionamento da misurare."""
    return types.GenerateContentConfig(
        system_instruction=ISTRUZIONI, response_mime_type="application/json", response_schema=Parametri,
        thinking_config=types.ThinkingConfig(thinking_level=livello), max_output_tokens=MAX_TOKEN)


async def una(candidato, testo: str, livello: str, giro: int, tick: int) -> dict:
    """Una chiamata misurata: la scrive in FILE_MISURE, la stampa e la ritorna.

    Chiavi della riga: cand, modello, livello, giro, tick, s (secondi), ok; se va bene anche pensiero, out, in
    (token) e aggr, quota (due valori della risposta, per vedere che è sensata); se fallisce err."""
    inizio = time.monotonic()
    misura = {"cand": candidato.nome, "modello": candidato.modello, "livello": livello, "giro": giro, "tick": tick}
    try:
        chiamata = _cliente(candidato).aio.models.generate_content(model=candidato.modello, contents=testo,
                                                                   config=config(livello))
        risposta = await asyncio.wait_for(chiamata, TEMPO_MASSIMO_S)
        misura["s"] = round(time.monotonic() - inizio, 2)
        consumo = risposta.usage_metadata
        misura["pensiero"] = getattr(consumo, "thoughts_token_count", None)
        misura["out"] = consumo.candidates_token_count
        misura["in"] = consumo.prompt_token_count
        grezzo = json.loads(risposta.text or "")
        misura["ok"] = isinstance(grezzo, dict) and "aggressivita" in grezzo
        misura["aggr"] = grezzo.get("aggressivita")
        misura["quota"] = grezzo.get("quota_sociale")
    except Exception as errore:  # noqa: BLE001
        misura["s"] = round(time.monotonic() - inizio, 2)
        misura["ok"] = False
        misura["err"] = repr(errore)[:ERRORE_MAX_CARATTERI]
    with FILE_MISURE.open("a") as file:
        file.write(json.dumps(misura) + "\n")
    print(json.dumps(misura), flush=True)
    return misura


async def main() -> None:
    """RIPETIZIONI giri per ogni livello; a ogni giro tutti i candidati insieme, sul turno che tocca."""
    lista = candidati()
    print("candidati:", [(candidato.nome, candidato.modello) for candidato in lista], flush=True)
    testi = {tick: prompt(tick) for tick in TURNI}
    giro = 0
    for ripetizione in range(RIPETIZIONI):
        for livello in LIVELLI:
            tick = TURNI[ripetizione % len(TURNI)]
            # come in gara: tutti i candidati insieme sullo stesso livello
            await asyncio.gather(*(una(candidato, testi[tick], livello, giro, tick) for candidato in lista))
            giro += 1


def _p90(secondi_ordinati: list[float]) -> float:
    """Il valore al 90% di una lista già ordinata (posizione arrotondata all'intero più vicino)."""
    ultima = len(secondi_ordinati) - 1
    return secondi_ordinati[min(ultima, int(round(QUANTILE * ultima)))]


def stampa_riepilogo() -> None:
    """Per ogni candidato e livello: chiamate, riuscite, mediana, p90 e massimo dei secondi, mediana dei token
    di pensiero. Conta tutte le righe di FILE_MISURE."""
    misure = [json.loads(riga) for riga in FILE_MISURE.read_text().splitlines()]
    print("\ncand  livello  n  ok  mediana  p90  max  pensiero_med")
    gruppi: dict[tuple, list[dict]] = {}
    for misura in misure:
        gruppi.setdefault((misura["cand"], misura["modello"], misura["livello"]), []).append(misura)
    for (candidato, modello, livello), del_gruppo in sorted(gruppi.items()):
        secondi = sorted(misura["s"] for misura in del_gruppo if misura["ok"])
        pensiero = [misura["pensiero"] or 0 for misura in del_gruppo if misura["ok"]]
        inizio_riga = f"{candidato:5} {modello:24} {livello:7} {len(del_gruppo):2}"
        if secondi:
            print(f"{inizio_riga} {len(secondi):2} {statistics.median(secondi):6.1f} {_p90(secondi):5.1f}"
                  f" {secondi[-1]:5.1f} {statistics.median(pensiero):6.0f}")
        else:
            print(f"{inizio_riga}  0  errori: {del_gruppo[0].get('err')}")


if __name__ == "__main__":
    asyncio.run(main())
    stampa_riepilogo()
