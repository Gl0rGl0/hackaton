"""Agente di gara. Configurazione in .env (vedi .env.example), avvio: .venv/bin/python agente.py"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

import sicurezza  # noqa: E402
import strategia  # noqa: E402
from arena_client import ArenaClient  # noqa: E402

USA_GEMINI = os.environ.get("USA_GEMINI", "0") == "1"
REGISTRAZIONI = Path(__file__).parent / "registrazioni"
log = logging.getLogger("agente")
client: ArenaClient | None = None


def salva(match_id, nome: str, dati) -> None:
    try:
        cartella = REGISTRAZIONI / str(match_id or "senza_match")
        cartella.mkdir(parents=True, exist_ok=True)
        (cartella / nome).write_text(json.dumps(dati, ensure_ascii=False))
    except Exception:  # noqa: BLE001  (salvare non deve mai far perdere il turno)
        log.exception("salvataggio fallito: %s", nome)


def tempo_gemini() -> float:
    timeout = float(((client.match_start if client else None) or {}).get("timeout_s") or 10)
    return max(1.0, min(timeout * 0.5, timeout - 4))


async def con_gemini(obs: dict, base: dict, diario: dict) -> dict:
    try:
        from gestore_cer.consulta import proponi
        p = await proponi(obs, tempo_gemini(), client.add_usage if client else None)
    except Exception as e:  # noqa: BLE001  (timeout, credenziali, quota, risposta strana)
        log.warning("Gemini non disponibile (%r): resto sulla strategia in codice", e)
        diario["gemini_errore"] = repr(e)[:200]
        return base
    diario["fonte"] = "gemini"
    diario["gemini"] = p
    log.info("Gemini (%s): %s", p.get("_fonte", "adk"), str(p.get("motivazione", ""))[:200])
    return strategia.applica_proposta(base, p)


async def decide(obs: dict) -> dict | None:
    match_id, tick = obs.get("match_id"), int(sicurezza.numero(obs.get("tick")))
    salva(match_id, f"tick_{tick:03d}.json", obs)
    diario: dict = {"fonte": "codice", "note": []}
    try:
        d = strategia.decide(obs)
        if USA_GEMINI:
            d = await con_gemini(obs, d, diario)
        d = sicurezza.valida(d, obs, diario["note"])
    except Exception as e:  # noqa: BLE001
        log.exception("turno %s: strategia fallita, uso la riserva", tick)
        diario.update(fonte="riserva", errore=repr(e)[:200])
        try:
            d = sicurezza.decisione_riserva(obs)
        except Exception:  # noqa: BLE001
            log.exception("turno %s: anche la riserva è fallita", tick)
            return None
    if diario["note"]:
        log.info("turno %s, correzioni: %s", tick, "; ".join(diario["note"]))
    salva(match_id, f"decisione_{tick:03d}.json", d)
    salva(match_id, f"diario_{tick:03d}.json", diario)
    return d


def evento(msg: dict) -> None:
    tipo = msg.get("type")
    if tipo == "match_start":
        salva(msg.get("match_id"), "match_start.json", msg)
    elif tipo == "tick_closed":
        log.info("turno %s chiuso: %s", msg.get("tick"), msg.get("status"))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    client = ArenaClient(
        os.environ["ARENA_URL"],
        os.environ["ARENA_TOKEN"],
        transport=os.environ.get("ARENA_TRANSPORT", "ws"),
        verify_tls=os.environ.get("ARENA_VERIFY_TLS", "1") != "0",
        on_event=evento,
    )
    log.info("avvio, Gemini %s", "attivo" if USA_GEMINI else "spento")
    # resta collegato tra una manche e l'altra
    client.run(decide, stop_on_match_end=False)
