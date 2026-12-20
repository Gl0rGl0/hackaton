"""L'agente di gara: per ogni osservazione una decisione valida, con una catena di ripiego (A6) che non perde
mai il turno, il diario di ogni scelta e la registrazione della partita. agente.py lo collega all'arena.

Catena di ripiego: decisione completa (contesto, strategia, Gemini) → senza Gemini → senza offerte e campagne
→ sicurezza.decisione_riserva → None. Ogni errore va nel diario col punto in cui è nato.

Il diario del turno (diario_NNN.json) è un dict; le chiavi, nell'ordine in cui compaiono:
  fonte             chi ha deciso: "codice" | "gemini" | "gemini_riuso" | "riserva"
  note              correzioni fatte dalla validazione
  versione          commit del codice in gara
  gemini_motivo, gemini_saltato, stratega_piani, gemini_errore, gemini, gemini_scartato   (solo con Gemini)
  livello           il livello della catena che ha prodotto la decisione
  anomalie          anomalie di lettura dell'osservazione
  errori, errore    tutti gli errori del turno ({"punto", "errore"}) e il primo, in una riga
  info, manche2     le note della strategia
Il replay fedele e le analisi leggono queste chiavi: nomi e ordine non si cambiano.
"""
from __future__ import annotations

import copy
import json
import logging
import os
import time
from dataclasses import dataclass, field

from cer import comuni, config, contesto, sicurezza, strategia
from cer.registrazione import Registro, riduci

log = logging.getLogger("agente")

# Lunghezza massima, in caratteri, dei testi che finiscono nel diario (errori) e nel log (motivazione di Gemini).
TESTO_MAX_CARATTERI = 200

# ---- tempo per Gemini (variabili d'ambiente e loro valori quando mancano, vedi .env.example) ----
# Quota del tempo del turno che si può dare a Gemini...
GEMINI_FRAZIONE_SE_MANCA = 0.5
# ...meno questi secondi, tenuti per il codice e per l'invio.
GEMINI_MARGINE_SE_MANCA_S = 3.0
# Con meno di questi secondi Gemini non si chiama.
GEMINI_MINIMO_SE_MANCA_S = 1.0
# Secondi del turno se né l'osservazione né match_start lo dicono.
TEMPO_TURNO_SE_MANCA_S = 10
# deadline_ms sopra questa soglia è un istante (millisecondi dal 1970), sotto è una durata in millisecondi.
SOGLIA_ISTANTE_MS = 1e11

# Numero di turno più alto che si accetta di leggere in un ack (−1 = turno non leggibile).
TICK_ACK_MAX = 10_000


def _decimale_da_env(nome: str, default: float) -> float:
    """Numero dalla variabile d'ambiente `nome`; `default` se manca o non è un numero."""
    try:
        return float(os.environ.get(nome, default))
    except ValueError:
        return default


def ben_formata(decisione) -> bool:
    """La decisione uscita da sicurezza.valida ha la forma minima e passa json senza NaN."""
    if not isinstance(decisione, dict):
        return False
    if not isinstance(decisione.get("listino"), dict) or not isinstance(decisione.get("permanenza"), dict):
        return False
    try:
        json.dumps(decisione, allow_nan=False)
    except (TypeError, ValueError):
        return False
    return True


@dataclass
class _Turno:
    """Il turno in corso, come lo vede la catena di ripiego: l'osservazione, il diario che si riempie strada
    facendo e gli errori incontrati, ognuno col punto in cui è nato."""
    obs: dict
    tick: int
    diario: dict
    errori: list[dict] = field(default_factory=list)

    def errore(self, punto: str, eccezione: BaseException) -> None:
        """Registra un errore nel log e fra gli errori del turno; la catena poi scende di livello."""
        log.error("turno %s: errore in %s: %r", self.tick, punto, eccezione, exc_info=eccezione)
        self.errori.append({"punto": punto, "errore": repr(eccezione)[:TESTO_MAX_CARATTERI]})

    def valida(self, proposta, livello: str, ctx: dict | None) -> dict | None:
        """La proposta passata da sicurezza.valida, oppure None se la validazione solleva o esce malformata.
        Solo quando va bene le correzioni entrano nelle note del diario e il diario prende il livello."""
        note: list[str] = []
        try:
            decisione = sicurezza.valida(proposta, self.obs, note, ctx)
        except Exception as eccezione:  # noqa: BLE001
            self.errore("valida", eccezione)
            return None
        if not ben_formata(decisione):
            self.errori.append({"punto": "valida", "errore": f"decisione malformata al livello {livello}"})
            return None
        self.diario["note"].extend(note)
        self.diario["livello"] = livello
        return decisione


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
        self._campagne_inviate: dict = {}

    @property
    def match_start(self) -> dict | None:
        """Il messaggio match_start della partita, tenuto dal client dell'arena (None senza client)."""
        return self.client.match_start if self.client else None

    # ------------------------------------------------------------------ Gemini

    def tempo_gemini(self, obs: dict | None = None) -> float:
        """Secondi concessi a Gemini in questo turno, dal tempo che il server dà al turno (deadline_ms
        dell'osservazione, altrimenti timeout_s della manche), lasciando margine al codice e all'invio.
        La gara fra modelli usa il minimo fra questo e GEMINI_FINESTRA_S."""
        deadline_ms = comuni.numero((obs or {}).get("deadline_ms"), default=-1)
        if deadline_ms > SOGLIA_ISTANTE_MS:  # timestamp assoluto in millisecondi
            tempo_turno_s = deadline_ms / 1000 - time.time()
        elif deadline_ms > 0:   # durata in millisecondi
            tempo_turno_s = deadline_ms / 1000
        else:
            tempo_turno_s = float((self.match_start or {}).get("timeout_s") or TEMPO_TURNO_SE_MANCA_S)
        frazione = _decimale_da_env("GEMINI_FRAZIONE", GEMINI_FRAZIONE_SE_MANCA)
        return tempo_turno_s * frazione - _decimale_da_env("GEMINI_MARGINE_S", GEMINI_MARGINE_SE_MANCA_S)

    @staticmethod
    def _con_gli_ultimi_parametri(obs: dict, base: dict) -> dict:
        """La decisione in codice con i parametri dell'ultima risposta di Gemini; senza risposte, `base` com'è."""
        from cer.gemini import cadenza
        parametri = cadenza.ultimi_parametri(obs)
        return strategia.applica_proposta(base, parametri) if parametri else base

    async def _chiedi_parametri(self, obs: dict, ctx: dict | None, tempo_s: float, finale: bool,
                                diario: dict) -> dict:
        """Chiama Gemini (mai più di `tempo_s` secondi) e ritorna i parametri che ha scelto.
        Solleva se Gemini non risponde in tempo o risponde male."""
        add_usage = self.client.add_usage if self.client else None
        if finale:  # lo stratega sceglie fra i piani già validi calcolati dal codice
            from cer.gemini import stratega
            parametri = await stratega.scegli(obs, ctx, tempo_s, add_usage)
            diario["stratega_piani"] = parametri.pop("_piani", None)
        else:
            from cer.gemini.consulta import proponi
            parametri = await proponi(obs, tempo_s, add_usage, ctx)
        return parametri

    async def con_gemini(self, obs: dict, base: dict, diario: dict, ctx: dict | None = None) -> dict:
        """La decisione in codice `base` con i parametri scelti da Gemini, e nel diario cosa è successo.

        Gemini non si chiama a ogni turno (cer/gemini/cadenza.py): quando non tocca, quando il turno è troppo
        corto o quando Gemini cade, valgono i parametri della sua ultima risposta; se non ce ne sono, `base`.
        I moduli di cer.gemini si importano qui dentro: senza USA_GEMINI non devono servire."""
        from cer.gemini import cadenza
        finale = config.da_contesto(ctx).finale if isinstance(ctx, dict) else False
        motivo = cadenza.motivo_chiamata(obs, ctx)
        if motivo is None:  # turno senza chiamata: riuso i parametri dell'ultima risposta di Gemini
            parametri = cadenza.ultimi_parametri(obs)
            if not parametri:
                return base
            diario["fonte"] = "gemini_riuso"
            diario["gemini"] = parametri
            return strategia.applica_proposta(base, parametri)
        diario["gemini_motivo"] = motivo
        tempo_s = self.tempo_gemini(obs)
        if tempo_s < _decimale_da_env("GEMINI_MINIMO_S", GEMINI_MINIMO_SE_MANCA_S):
            # turno troppo corto: niente Gemini, riprovo al prossimo
            diario["gemini_saltato"] = f"tempo {tempo_s:.1f}s"
            return self._con_gli_ultimi_parametri(obs, base)
        try:
            parametri = await self._chiedi_parametri(obs, ctx, tempo_s, finale, diario)
        except Exception as eccezione:  # noqa: BLE001  (timeout, credenziali, quota, risposta strana)
            log.warning("Gemini non disponibile (%r): resto sulla strategia in codice", eccezione)
            diario["gemini_errore"] = repr(eccezione)[:TESTO_MAX_CARATTERI]
            return self._con_gli_ultimi_parametri(obs, base)
        diario["fonte"] = "gemini"
        diario["gemini"] = parametri
        diario["_gemini_da_ricordare"] = parametri
        motivazione = str(parametri.get("motivazione", ""))[:TESTO_MAX_CARATTERI]
        log.info("Gemini [%s] (%s): %s", motivo, parametri.get("_fonte", "adk"), motivazione)
        return strategia.applica_proposta(base, parametri)

    # ------------------------------------------------------------------ decisione del turno

    async def decide(self, obs: dict) -> dict | None:
        """Decisione del turno lungo la catena di ripiego; salva osservazione, decisione e diario.
        None solo se cade anche la decisione di riserva."""
        obs = obs if isinstance(obs, dict) else {}
        match_id, tick = obs.get("match_id"), int(comuni.numero(obs.get("tick")))
        self.match_corrente = match_id or self.match_corrente
        self.registro.salva(match_id, f"tick_{tick:03d}.json", obs)
        turno = _Turno(obs, tick, diario={"fonte": "codice", "note": [], "versione": self.versione})

        ctx = self._contesto(turno)
        base = self._strategia_in_codice(turno, ctx)
        base_info = copy.deepcopy(strategia.memoria.get("info") or {}) if base is not None else None

        decisione = None
        if base is not None and self.usa_gemini:
            decisione = await self._livello_completa(turno, base, ctx)
        if decisione is None and base is not None:
            decisione = self._livello_senza_gemini(turno, base, ctx)
        if decisione is None:
            decisione = self._livello_senza_offerte(turno, base, ctx)
        if decisione is None:
            decisione = self._livello_riserva(turno, ctx)

        _chiudi_diario(turno, ctx, base, base_info)
        if turno.diario["note"]:
            log.info("turno %s, correzioni: %s", tick, "; ".join(turno.diario["note"]))
        if decisione is None:
            log.error("turno %s: nessuna decisione possibile", tick)
            self.registro.salva(match_id, f"diario_{tick:03d}.json", turno.diario)
            return None
        self._campagne_inviate[(self.match_corrente, tick)] = bool(decisione.get("campagne"))
        try:
            contesto.dopo_decisione(obs, decisione, ctx)
        except Exception as eccezione:  # noqa: BLE001
            turno.errore("dopo_decisione", eccezione)
            turno.diario["errori"] = turno.errori
        self.registro.salva(match_id, f"decisione_{tick:03d}.json", decisione)
        self.registro.salva(match_id, f"diario_{tick:03d}.json", turno.diario)
        return decisione

    def _contesto(self, turno: _Turno) -> dict | None:
        """Contesto del turno; None se la preparazione solleva (la strategia allora è quella del tag manche-1)."""
        try:
            return contesto.prepara(turno.obs, self.match_start)
        except Exception as eccezione:  # noqa: BLE001
            turno.errore("contesto", eccezione)
            return None

    def _strategia_in_codice(self, turno: _Turno, ctx: dict | None) -> dict | None:
        """La decisione della strategia in codice, senza Gemini; None se solleva."""
        try:
            return strategia.decide(turno.obs, None, ctx)
        except Exception as eccezione:  # noqa: BLE001
            turno.errore("strategia", eccezione)
            return None

    async def _livello_completa(self, turno: _Turno, base: dict, ctx: dict | None) -> dict | None:
        """Livello 1, completa: strategia con contesto, poi Gemini."""
        try:
            completa = await self.con_gemini(turno.obs, base, turno.diario, ctx)
        except Exception as eccezione:  # noqa: BLE001
            turno.errore("gemini", eccezione)
            completa = None
        if completa is None:
            return None
        res = turno.valida(completa, "completa", ctx)
        p_ric = turno.diario.pop("_gemini_da_ricordare", None)
        if res is not None and p_ric is not None:
            from cer.gemini import cadenza
            cadenza.ricorda(turno.obs, p_ric)
        return res

    def _livello_senza_gemini(self, turno: _Turno, base: dict, ctx: dict | None) -> dict | None:
        """Livello 2, senza Gemini: la decisione della strategia in codice. Con Gemini spento è la strada normale
        e il livello resta "completa"."""
        if self.usa_gemini:  # Gemini caduto o scartato: il replay fedele non deve riapplicarne i parametri
            turno.diario["fonte"] = "codice"
            if "gemini" in turno.diario:
                turno.diario["gemini_scartato"] = turno.diario.pop("gemini")
        return turno.valida(base, "completa" if not self.usa_gemini else "senza_gemini", ctx)

    def _livello_senza_offerte(self, turno: _Turno, base: dict | None, ctx: dict | None) -> dict | None:
        """Livello 3, senza offerte e campagne (se la strategia col contesto è caduta, quella del tag manche-1).
        Si valida prima col contesto e, se non passa, senza."""
        ridotta = base
        if ridotta is None:
            try:
                ridotta = strategia.decide(turno.obs, None, None)
            except Exception as eccezione:  # noqa: BLE001
                turno.errore("strategia", eccezione)
        if not isinstance(ridotta, dict):
            return None
        ridotta = {**ridotta, "offerte": [], "campagne": []}
        return turno.valida(ridotta, "senza_offerte", ctx) or turno.valida(ridotta, "senza_offerte", None)

    def _livello_riserva(self, turno: _Turno, ctx: dict | None = None) -> dict | None:
        """Livello 4, riserva: nessuna spesa, solo il minimo sociale. None se cade anche questa."""
        turno.diario["fonte"] = "riserva"
        try:
            decisione = sicurezza.decisione_riserva(turno.obs, ctx)
            if not ben_formata(decisione):
                raise ValueError("riserva malformata")
            turno.diario["livello"] = "riserva"
            return decisione
        except Exception as eccezione:  # noqa: BLE001
            turno.errore("riserva", eccezione)
            return None

    # ------------------------------------------------------------------ eventi dell'arena

    def evento(self, messaggio: dict) -> None:
        """Riceve gli eventi dell'arena diversi dall'osservazione (inizio e fine partita, turno chiuso, ack) e li
        salva fra i file della partita. Non solleva mai."""
        try:
            tipo = messaggio.get("type")
            if tipo == "match_start":
                self.match_corrente = messaggio.get("match_id")
                self.registro.salva(messaggio.get("match_id"), "match_start.json", messaggio)
            elif tipo == "tick_closed":
                log.info("turno %s chiuso: %s", messaggio.get("tick"), messaggio.get("status"))
            elif tipo == "ack":
                self._ack(messaggio)
            elif tipo == "match_end":
                self.registro.salva(messaggio.get("match_id") or self.match_corrente, "match_end.json", messaggio)
        except Exception:  # noqa: BLE001  (un evento strano non deve fermare il client)
            log.exception("evento non gestito")

    def _ack(self, messaggio: dict) -> None:
        """Salva la risposta dell'arena a una decisione inviata."""
        mid = messaggio.get("match_id") or self.match_corrente
        tick = int(comuni.numero(messaggio.get("tick"), -1, TICK_ACK_MAX, -1))
        self.registro.salva(mid, f"ack_{tick:03d}.json", messaggio)
        if (messaggio.get("accepted") is False and not messaggio.get("late")
                and self._campagne_inviate.get((mid, tick))):
            from cer.offerte import campagne
            campagne.segna_ack({"stato": contesto.stato_partita()}, False)


def _chiudi_diario(turno: _Turno, ctx: dict | None, base: dict | None, base_info: dict | None = None) -> None:
    """Aggiunge al diario, in quest'ordine: anomalie di lettura, errori del turno (prima quelli della catena, poi
    quelli dei moduli caduti nel contesto), note della strategia."""
    diario, errori = turno.diario, turno.errori
    if isinstance(ctx, dict):
        for errore_contesto in ctx.get("errori") or []:
            errori.append({"punto": "contesto", "errore": str(errore_contesto)[:TESTO_MAX_CARATTERI]})
        if ctx.get("anomalie"):
            diario["anomalie"] = riduci(ctx["anomalie"])
    if errori:
        diario["errori"] = errori
        primo = errori[0]
        diario["errore"] = f"{primo['punto']}: {primo['errore']}"[:TESTO_MAX_CARATTERI]
    if base is not None:
        if diario.get("fonte") == "codice" and base_info is not None:
            info = base_info
        else:
            info = strategia.memoria.get("info") or {}
        diario["info"] = riduci(info)
        if info.get("manche2"):
            diario["manche2"] = riduci(info["manche2"])
