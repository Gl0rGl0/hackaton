"""Agente di gara. Configurazione in .env (vedi .env.example), avvio: .venv/bin/python agente.py"""
from __future__ import annotations

import json
import logging
import math
import os
import subprocess
import time
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

from cer import comuni  # noqa: E402
from cer import contesto  # noqa: E402
from cer import sicurezza  # noqa: E402
from cer import strategia  # noqa: E402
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
    dm = comuni.numero((obs or {}).get("deadline_ms"), default=-1)
    if dm > 1e11:  # timestamp assoluto in millisecondi
        residuo = dm / 1000 - time.time()
    elif dm > 0:   # durata in millisecondi
        residuo = dm / 1000
    else:
        residuo = float(((client.match_start if client else None) or {}).get("timeout_s") or 10)
    return residuo * _env_f("GEMINI_FRAZIONE", 0.5) - _env_f("GEMINI_MARGINE_S", 3.0)


async def con_gemini(obs: dict, base: dict, diario: dict) -> dict:
    from cer.gemini import cadenza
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
        from cer.gemini.consulta import proponi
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


def _versione_codice() -> str:
    """Commit del codice in gara, letto una volta all'avvio (solo lettura; "ignota" se git non risponde)."""
    try:
        r = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=Path(__file__).parent,
                           capture_output=True, text=True, timeout=5)
        return r.stdout.strip() or "ignota"
    except Exception:  # noqa: BLE001
        return "ignota"


VERSIONE = _versione_codice()
_match_corrente: dict = {"id": None}  # per gli ack, che possono arrivare senza match_id


def _riduci(x, prof: int = 0):
    """Copia piccola e serializzabile in json di info/contesto per il diario (liste e testi accorciati)."""
    if prof > 5:
        return "..."
    if x is None or isinstance(x, (bool, int)):
        return x
    if isinstance(x, float):
        return round(x, 4) if math.isfinite(x) else None
    if isinstance(x, str):
        return x[:200]
    if isinstance(x, dict):
        return {str(k)[:60]: _riduci(v, prof + 1) for k, v in list(x.items())[:60]}
    if isinstance(x, (list, tuple, set)):
        return [_riduci(v, prof + 1) for v in list(x)[:30]]
    return repr(x)[:120]


def _corretta(d) -> bool:
    """La decisione uscita da sicurezza.valida ha la forma minima e passa json senza NaN."""
    if not isinstance(d, dict) or not isinstance(d.get("listino"), dict) or not isinstance(d.get("permanenza"), dict):
        return False
    try:
        json.dumps(d, allow_nan=False)
    except (TypeError, ValueError):
        return False
    return True


async def decide(obs: dict) -> dict | None:
    """Catena di ripiego (A6): decisione completa (contesto, strategia, Gemini) → senza Gemini → senza offerte
    e campagne → sicurezza.decisione_riserva → None. Ogni errore va nel diario col punto in cui è nato."""
    obs = obs if isinstance(obs, dict) else {}
    match_id, tick = obs.get("match_id"), int(comuni.numero(obs.get("tick")))
    _match_corrente["id"] = match_id or _match_corrente["id"]
    salva(match_id, f"tick_{tick:03d}.json", obs)
    diario: dict = {"fonte": "codice", "note": [], "versione": VERSIONE}
    errori: list[dict] = []

    def errore(punto: str, e: BaseException) -> None:
        log.error("turno %s: errore in %s: %r", tick, punto, e, exc_info=e)
        errori.append({"punto": punto, "errore": repr(e)[:200]})

    def valida(d, livello: str, c) -> dict | None:
        note: list[str] = []
        try:
            out = sicurezza.valida(d, obs, note, c)
        except Exception as e:  # noqa: BLE001
            errore("valida", e)
            return None
        if not _corretta(out):
            errori.append({"punto": "valida", "errore": f"decisione malformata al livello {livello}"})
            return None
        diario["note"].extend(note)
        diario["livello"] = livello
        return out

    ctx = None
    try:
        ctx = contesto.prepara(obs, client.match_start if client else None)
    except Exception as e:  # noqa: BLE001
        errore("contesto", e)
    base = None
    try:
        base = strategia.decide(obs, None, ctx)
    except Exception as e:  # noqa: BLE001
        errore("strategia", e)

    d = None
    # 1. completa: strategia con contesto, poi Gemini
    if base is not None and USA_GEMINI:
        try:
            completa = await con_gemini(obs, base, diario)
        except Exception as e:  # noqa: BLE001
            errore("gemini", e)
            completa = None
        if completa is not None:
            d = valida(completa, "completa", ctx)
    # 2. senza Gemini
    if d is None and base is not None:
        if USA_GEMINI:  # Gemini caduto o scartato: il replay fedele non deve riapplicarne i parametri
            diario["fonte"] = "codice"
            if "gemini" in diario:
                diario["gemini_scartato"] = diario.pop("gemini")
        d = valida(base, "completa" if not USA_GEMINI else "senza_gemini", ctx)
    # 3. senza offerte e campagne (se la strategia col contesto è caduta, quella del tag manche-1)
    if d is None:
        ridotta = base
        if ridotta is None:
            try:
                ridotta = strategia.decide(obs, None, None)
            except Exception as e:  # noqa: BLE001
                errore("strategia", e)
        if isinstance(ridotta, dict):
            ridotta = {**ridotta, "offerte": [], "campagne": []}
            d = valida(ridotta, "senza_offerte", ctx) or valida(ridotta, "senza_offerte", None)
    # 4. riserva: nessuna spesa, solo il minimo sociale
    if d is None:
        diario["fonte"] = "riserva"
        try:
            d = sicurezza.decisione_riserva(obs)
            if not _corretta(d):
                raise ValueError("riserva malformata")
            diario["livello"] = "riserva"
        except Exception as e:  # noqa: BLE001
            errore("riserva", e)
            d = None

    if isinstance(ctx, dict):
        for s in ctx.get("errori") or []:
            errori.append({"punto": "contesto", "errore": str(s)[:200]})
        if ctx.get("anomalie"):
            diario["anomalie"] = _riduci(ctx["anomalie"])
    if errori:
        diario["errori"] = errori
        diario["errore"] = f"{errori[0]['punto']}: {errori[0]['errore']}"[:200]
    if base is not None:
        info = strategia._memoria.get("info") or {}
        diario["info"] = _riduci(info)
        if info.get("manche2"):
            diario["manche2"] = _riduci(info["manche2"])
    if diario["note"]:
        log.info("turno %s, correzioni: %s", tick, "; ".join(diario["note"]))
    if d is None:
        log.error("turno %s: nessuna decisione possibile", tick)
        salva(match_id, f"diario_{tick:03d}.json", diario)
        return None
    try:
        contesto.dopo_decisione(obs, d, ctx)
    except Exception as e:  # noqa: BLE001
        errore("dopo_decisione", e)
        diario["errori"] = errori
    salva(match_id, f"decisione_{tick:03d}.json", d)
    salva(match_id, f"diario_{tick:03d}.json", diario)
    return d


def evento(msg: dict) -> None:
    try:
        tipo = msg.get("type")
        if tipo == "match_start":
            _match_corrente["id"] = msg.get("match_id")
            salva(msg.get("match_id"), "match_start.json", msg)
        elif tipo == "tick_closed":
            log.info("turno %s chiuso: %s", msg.get("tick"), msg.get("status"))
        elif tipo == "ack":
            t = int(comuni.numero(msg.get("tick"), -1, 10_000, -1))
            salva(msg.get("match_id") or _match_corrente["id"], f"ack_{t:03d}.json", msg)
            if msg.get("accepted") is False:  # un rifiuto spegne le campagne per tutta la partita
                from cer.offerte import campagne
                campagne.segna_ack({"stato": contesto._stato}, False)
        elif tipo == "match_end":
            salva(msg.get("match_id") or _match_corrente["id"], "match_end.json", msg)
    except Exception:  # noqa: BLE001  (un evento strano non deve fermare il client)
        log.exception("evento non gestito")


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
