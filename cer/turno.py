"""L'agente di gara: per ogni osservazione una decisione valida, con una catena di ripiego (A6) che non perde
mai il turno, il diario di ogni scelta e la registrazione della partita. agente.py lo collega all'arena.

Catena di ripiego: decisione completa (contesto, strategia, Gemini) → senza Gemini → senza offerte e campagne
→ sicurezza.decisione_riserva → None. Ogni errore va nel diario col punto in cui è nato.
"""
from __future__ import annotations

import json
import logging
import os
import time

from cer import comuni, contesto, sicurezza, strategia
from cer.registrazione import Registro, riduci

log = logging.getLogger("agente")


def _env_f(nome: str, default: float) -> float:
    try:
        return float(os.environ.get(nome, default))
    except ValueError:
        return default


def ben_formata(d) -> bool:
    """La decisione uscita da sicurezza.valida ha la forma minima e passa json senza NaN."""
    if not isinstance(d, dict) or not isinstance(d.get("listino"), dict) or not isinstance(d.get("permanenza"), dict):
        return False
    try:
        json.dumps(d, allow_nan=False)
    except (TypeError, ValueError):
        return False
    return True


class Agente:
    """client: ArenaClient (match_start, add_usage) o None nelle prove; usa_gemini: Gemini sceglie i parametri;
    registro: dove si salvano i file della partita; versione: commit del codice, scritto in ogni diario."""

    def __init__(self, client=None, usa_gemini: bool = False, registro: Registro | None = None,
                 versione: str = "ignota"):
        self.client = client
        self.usa_gemini = usa_gemini
        self.registro = registro if registro is not None else Registro()
        self.versione = versione
        self.match_corrente = None  # per gli ack, che possono arrivare senza match_id

    @property
    def match_start(self) -> dict | None:
        return self.client.match_start if self.client else None

    # ------------------------------------------------------------------ Gemini

    def tempo_gemini(self, obs: dict | None = None) -> float:
        """Secondi concessi a Gemini in questo turno, dal tempo che il server dà al turno (deadline_ms
        dell'osservazione, altrimenti timeout_s della manche), lasciando margine al codice e all'invio.
        La gara fra modelli usa il minimo fra questo e GEMINI_FINESTRA_S."""
        dm = comuni.numero((obs or {}).get("deadline_ms"), default=-1)
        if dm > 1e11:  # timestamp assoluto in millisecondi
            residuo = dm / 1000 - time.time()
        elif dm > 0:   # durata in millisecondi
            residuo = dm / 1000
        else:
            residuo = float((self.match_start or {}).get("timeout_s") or 10)
        return residuo * _env_f("GEMINI_FRAZIONE", 0.5) - _env_f("GEMINI_MARGINE_S", 3.0)

    async def con_gemini(self, obs: dict, base: dict, diario: dict, ctx: dict | None = None) -> dict:
        from cer import config
        from cer.gemini import cadenza
        finale = config.da_contesto(ctx).finale if isinstance(ctx, dict) else False
        motivo = cadenza.motivo_chiamata(obs)
        if motivo is None:  # turno senza chiamata: riuso i parametri dell'ultima risposta di Gemini
            p = cadenza.ultimi_parametri(obs)
            if not p:
                return base
            diario["fonte"] = "gemini_riuso"
            diario["gemini"] = p
            return strategia.applica_proposta(base, p)
        diario["gemini_motivo"] = motivo
        tempo = self.tempo_gemini(obs)
        if tempo < _env_f("GEMINI_MINIMO_S", 1.0):  # turno troppo corto: niente Gemini, riprovo al prossimo
            diario["gemini_saltato"] = f"tempo {tempo:.1f}s"
            p = cadenza.ultimi_parametri(obs)
            return strategia.applica_proposta(base, p) if p else base
        try:
            add_usage = self.client.add_usage if self.client else None
            if finale:  # lo stratega sceglie fra i piani già validi calcolati dal codice
                from cer.gemini import stratega
                p = await stratega.scegli(obs, ctx, tempo, add_usage)
                diario["stratega_piani"] = p.pop("_piani", None)
            else:
                from cer.gemini.consulta import proponi
                p = await proponi(obs, tempo, add_usage)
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

    # ------------------------------------------------------------------ decisione del turno

    async def decide(self, obs: dict) -> dict | None:
        """Decisione del turno lungo la catena di ripiego; salva osservazione, decisione e diario."""
        obs = obs if isinstance(obs, dict) else {}
        match_id, tick = obs.get("match_id"), int(comuni.numero(obs.get("tick")))
        self.match_corrente = match_id or self.match_corrente
        self.registro.salva(match_id, f"tick_{tick:03d}.json", obs)
        diario: dict = {"fonte": "codice", "note": [], "versione": self.versione}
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
            if not ben_formata(out):
                errori.append({"punto": "valida", "errore": f"decisione malformata al livello {livello}"})
                return None
            diario["note"].extend(note)
            diario["livello"] = livello
            return out

        ctx = None
        try:
            ctx = contesto.prepara(obs, self.match_start)
        except Exception as e:  # noqa: BLE001
            errore("contesto", e)
        base = None
        try:
            base = strategia.decide(obs, None, ctx)
        except Exception as e:  # noqa: BLE001
            errore("strategia", e)

        d = None
        # 1. completa: strategia con contesto, poi Gemini
        if base is not None and self.usa_gemini:
            try:
                completa = await self.con_gemini(obs, base, diario, ctx)
            except Exception as e:  # noqa: BLE001
                errore("gemini", e)
                completa = None
            if completa is not None:
                d = valida(completa, "completa", ctx)
        # 2. senza Gemini
        if d is None and base is not None:
            if self.usa_gemini:  # Gemini caduto o scartato: il replay fedele non deve riapplicarne i parametri
                diario["fonte"] = "codice"
                if "gemini" in diario:
                    diario["gemini_scartato"] = diario.pop("gemini")
            d = valida(base, "completa" if not self.usa_gemini else "senza_gemini", ctx)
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
                if not ben_formata(d):
                    raise ValueError("riserva malformata")
                diario["livello"] = "riserva"
            except Exception as e:  # noqa: BLE001
                errore("riserva", e)
                d = None

        if isinstance(ctx, dict):
            for s in ctx.get("errori") or []:
                errori.append({"punto": "contesto", "errore": str(s)[:200]})
            if ctx.get("anomalie"):
                diario["anomalie"] = riduci(ctx["anomalie"])
        if errori:
            diario["errori"] = errori
            diario["errore"] = f"{errori[0]['punto']}: {errori[0]['errore']}"[:200]
        if base is not None:
            info = strategia.memoria.get("info") or {}
            diario["info"] = riduci(info)
            if info.get("manche2"):
                diario["manche2"] = riduci(info["manche2"])
        if diario["note"]:
            log.info("turno %s, correzioni: %s", tick, "; ".join(diario["note"]))
        if d is None:
            log.error("turno %s: nessuna decisione possibile", tick)
            self.registro.salva(match_id, f"diario_{tick:03d}.json", diario)
            return None
        try:
            contesto.dopo_decisione(obs, d, ctx)
        except Exception as e:  # noqa: BLE001
            errore("dopo_decisione", e)
            diario["errori"] = errori
        self.registro.salva(match_id, f"decisione_{tick:03d}.json", d)
        self.registro.salva(match_id, f"diario_{tick:03d}.json", diario)
        return d

    # ------------------------------------------------------------------ eventi dell'arena

    def evento(self, msg: dict) -> None:
        try:
            tipo = msg.get("type")
            if tipo == "match_start":
                self.match_corrente = msg.get("match_id")
                self.registro.salva(msg.get("match_id"), "match_start.json", msg)
            elif tipo == "tick_closed":
                log.info("turno %s chiuso: %s", msg.get("tick"), msg.get("status"))
            elif tipo == "ack":
                t = int(comuni.numero(msg.get("tick"), -1, 10_000, -1))
                self.registro.salva(msg.get("match_id") or self.match_corrente, f"ack_{t:03d}.json", msg)
                if msg.get("accepted") is False:  # un rifiuto spegne le campagne per tutta la partita
                    from cer.offerte import campagne
                    campagne.segna_ack({"stato": contesto.stato_partita()}, False)
            elif tipo == "match_end":
                self.registro.salva(msg.get("match_id") or self.match_corrente, "match_end.json", msg)
        except Exception:  # noqa: BLE001  (un evento strano non deve fermare il client)
            log.exception("evento non gestito")
