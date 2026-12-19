"""Agente di gara. Configurazione in .env (vedi .env.example), avvio: .venv/bin/python agente.py"""
from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

import contesto  # noqa: E402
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


def _env_f(nome: str, default: float) -> float:
    try:
        return float(os.environ.get(nome, default))
    except ValueError:
        return default


def tempo_gemini(obs: dict | None = None) -> float:
    """Secondi concessi a Gemini in questo turno, dal tempo che il server dà al turno (deadline_ms
    dell'osservazione, altrimenti timeout_s della manche), lasciando margine al codice e all'invio.
    La gara fra modelli usa il minimo fra questo e GEMINI_FINESTRA_S."""
    dm = sicurezza.numero((obs or {}).get("deadline_ms"), default=-1)
    if dm > 1e11:  # timestamp assoluto in millisecondi
        residuo = dm / 1000 - time.time()
    elif dm > 0:   # durata in millisecondi
        residuo = dm / 1000
    else:
        residuo = float(((client.match_start if client else None) or {}).get("timeout_s") or 10)
    return residuo * _env_f("GEMINI_FRAZIONE", 0.5) - _env_f("GEMINI_MARGINE_S", 3.0)


async def con_gemini(obs: dict, base: dict, diario: dict) -> dict:
    from gestore_cer import cadenza
    motivo = cadenza.motivo_chiamata(obs)
    if motivo is None:  # turno senza chiamata: riuso i parametri dell'ultima risposta di Gemini
        p = cadenza.ultimi_parametri(obs)
        if not p:
            return base
        diario["fonte"] = "gemini_riuso"
        diario["gemini"] = p
        return strategia.applica_proposta(base, p)
    diario["gemini_motivo"] = motivo
    tempo = tempo_gemini(obs)
    if tempo < _env_f("GEMINI_MINIMO_S", 1.0):  # turno troppo corto: niente Gemini, riprovo al prossimo
        diario["gemini_saltato"] = f"tempo {tempo:.1f}s"
        p = cadenza.ultimi_parametri(obs)
        return strategia.applica_proposta(base, p) if p else base
    try:
        from gestore_cer.consulta import proponi
        p = await proponi(obs, tempo, client.add_usage if client else None)
    except Exception as e:  # noqa: BLE001  (timeout, credenziali, quota, risposta strana)
        log.warning("Gemini non disponibile (%r): resto sulla strategia in codice", e)
        diario["gemini_errore"] = repr(e)[:200]
        p = cadenza.ultimi_parametri(obs)
        return strategia.applica_proposta(base, p) if p else base
    cadenza.ricorda(obs, p)
    diario["fonte"] = "gemini"
    diario["gemini"] = p
    log.info("Gemini [%s] (%s): %s", motivo, p.get("_fonte", "adk"), str(p.get("motivazione", ""))[:200])
    return strategia.applica_proposta(base, p)


async def decide(obs: dict) -> dict | None:
    match_id, tick = obs.get("match_id"), int(sicurezza.numero(obs.get("tick")))
    salva(match_id, f"tick_{tick:03d}.json", obs)
    diario: dict = {"fonte": "codice", "note": []}
    ctx = None
    try:
        ctx = contesto.prepara(obs, client.match_start if client else None)
        d = strategia.decide(obs, None, ctx)
        if USA_GEMINI:
            d = await con_gemini(obs, d, diario)
        d = sicurezza.valida(d, obs, diario["note"], ctx)
        m2 = strategia._memoria.get("info", {}).get("manche2")
        if m2:
            diario["manche2"] = m2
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
    contesto.dopo_decisione(obs, d, ctx)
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
