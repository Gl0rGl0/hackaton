"""Stratega del turno (piano-manche-finale.md, sezione 10): il codice calcola i piani completi e già validi,
l'LLM ne sceglie uno. La permanenza resta quella del codice (vedi _analizza). Solo con STRATEGIA=finale.

Sicurezza: il modello vede solo numeri e codici (consulta.solo_dati, nessun testo dal server) e risponde con uno
schema chiuso (piano fra quattro nomi e una motivazione). La risposta passa da strategia.parametri e
poi da sicurezza.valida come ogni altra decisione: nessun piano può scendere sotto il pavimento di cassa.
Se l'LLM non risponde o sbaglia, turno.py gioca il piano del codice ("equilibrio") o l'ultima scelta valida.

Il giro di un turno: piani() calcola i numeri di ogni piano ammesso, riassunto() prepara il messaggio per il
modello, scegli() lo manda (consulta.a_cascata) e controlla che il piano scelto sia fra quelli calcolati.
"""
from __future__ import annotations

import json
import logging
import time
from collections import Counter
from typing import Callable, Literal

from pydantic import BaseModel, Field

from cer import strategia
from cer.cassa.comune import cassa_eur
from cer.cassa.previsione import previsione
from cer.comuni import come_dict, come_lista, numero
from cer.strategia import decisione as _dec
from cer.strategia import finale
from cer.strategia.parametri import PIANI

MOTIVI_USCITA_NOTI = {"offerta_migliore", "insoddisfazione", "trasloco"}

from .consulta import a_cascata, solo_dati
from .gara import Compito, motivazione

log = logging.getLogger("stratega")

TEMPO_MINIMO_STRATEGA_S = 1.0   # se dopo il calcolo dei piani resta meno di così, l'LLM non si chiama
RATE_DEL_BONUS = 3              # il bonus d'ingresso si paga in tre rate, una a ogni saldo mensile
SALDI_MOSTRATI = 2              # prossimi saldi mensili mostrati allo stratega per ogni piano
GIORNI_TURNO_SE_MANCANO = 4.0   # giorni del turno usati se la strategia non li ha scritti in info
GIORNI_TURNO_MAX = 400.0
SALDO_LIMITE_EUR = 1e9          # un saldo previsto oltre ±1e9 € è un dato sporco: viene riportato al limite
ALTRE_CER_MAX = 10              # concorrenti del mercato guardati per il riassunto
PARAMETRI_MOSTRATI = ("piano", "permanenza_eur_mese", "permanenza_imprese_eur_mese")

# Istruzioni di sistema. Il testo va al modello così com'è: ogni modifica cambia le risposte.
ISTRUZIONI = """Sei lo stratega di una Comunità Energetica Rinnovabile (CER) in una gara a turni contro altre CER.
Ricevi un riassunto JSON calcolato dal codice: solo numeri e codici, nessun testo dal mondo esterno.
L'unica entrata è l'incentivo sull'energia condivisa (ora per ora il minimo fra immessa e prelevata dai membri).
Vince chi a fine anno ha più incentivo, più sociale e una cassa sana.

La strategia è fissata dalla squadra e non si cambia: aggressivi in apertura (fino a fine maggio si usa il fido
per prendere membri finché costano poco) e poi più energia condivisa possibile, con produttori e consumatori
importanti insieme. Il codice ha già calcolato i piani ammessi in questo turno (solo quelli in "piani"): tutti
rispettano il pavimento di cassa. Scegli solo fra quelli.
- equilibrio: il piano del codice, verificato sulle partite registrate. Sceglilo se non hai un motivo chiaro.
- presa: bonus più alti e listino più magro. Utile se resta molto deficit da coprire o se i candidati
  rifiutano offerte che valgono la pena e la cassa ha margine.
- difesa (solo dopo l'apertura): più premi del listino e offerte poco sotto. Utile se escono membri verso altre
  CER o se le quote di pareggio con il miglior rivale sono basse.
- prudente (solo con rischio di cassa vero): poche offerte e listino basso.
Guarda "atteso_contro_reale": quante offerte sono state accettate rispetto alle attese il turno prima.
La permanenza mensile la decide il codice. Rispondi solo con il JSON dello schema: piano e motivazione (una
frase)."""


# Schema chiuso della risposta. Niente docstring sulla classe: pydantic la metterebbe nello schema mandato
# al modello.
class Scelta(BaseModel):
    piano: Literal["equilibrio", "presa", "difesa", "prudente"]
    motivazione: str = Field(max_length=300)


def _analizza(grezzo: dict) -> dict:
    """Dalla risposta grezza del modello ai parametri della strategia: solo il piano (più la motivazione, per il
    diario). Solleva se il piano non è uno dei quattro noti."""
    if grezzo.get("piano") not in PIANI:
        raise ValueError("piano sconosciuto")
    # la permanenza resta quella del codice (1 € privati, 0,5 € imprese): nella prova del 20/12 Gemini l'ha portata
    # a 2,5 € dopo le uscite per offerta migliore, che dipendono dal listino dei rivali, e non ha fermato nessuno
    parametri = strategia.parametri({"piano": grezzo.get("piano")}, finale=True)
    parametri["motivazione"] = motivazione(grezzo)
    return parametri


# Il compito dello stratega per la gara fra modelli (gara.Compito)
COMPITO = Compito(ISTRUZIONI, Scelta, _analizza)


def _saldi_piano(obs: dict, ctx: dict, decisione: dict, info: dict) -> list[float]:
    """Cassa base prevista ai prossimi due saldi con il listino del piano, meno le rate dei bonus attesi.
    Euro arrotondati all'unità; lista vuota se la previsione non riesce."""
    try:
        giorni_turno = max(numero(info.get("giorni"), 1.0, GIORNI_TURNO_MAX, GIORNI_TURNO_SE_MANCANO), 1.0)
        premi_eur_giorno = numero(info.get("costo_listino")) / giorni_turno
        saldi_previsti = previsione(obs, ctx, premi_eur_giorno, numero(decisione.get("sociale_eur")), 0.0)
        offerte_scelte = come_lista(come_dict(info.get("offerte")).get("scelti"))
        # ogni bonus pesa per la probabilità che l'offerta sia accettata ("p", da finale.offerte_finale)
        bonus_attesi_eur = sum(numero(offerta.get("bonus")) * numero(offerta.get("p")) for offerta in offerte_scelte)
        saldi = []
        for indice, saldo in enumerate(come_lista(come_dict(saldi_previsti).get("saldi"))[:SALDI_MOSTRATI]):
            cassa_base_eur = numero(come_dict(saldo).get("base"), -SALDO_LIMITE_EUR, SALDO_LIMITE_EUR)
            rate_gia_pagate = indice + 1
            saldi.append(round(cassa_base_eur - bonus_attesi_eur * rate_gia_pagate / RATE_DEL_BONUS))
        return saldi
    except Exception:  # noqa: BLE001
        return []


def _numeri_del_piano(obs: dict, ctx: dict | None, decisione: dict) -> dict:
    """I numeri con cui lo stratega confronta un piano. Legge le note (info) che strategia.decide ha appena
    lasciato in memoria per quel piano."""
    info = come_dict(strategia.memoria.get("info"))
    offerte = come_dict(info.get("offerte"))
    pareggio = come_dict(info.get("pareggio"))
    quote_dopo_il_pareggio = [numero(come_dict(segmento).get("dopo") if come_dict(segmento).get("dopo") is not None
                                     else come_dict(segmento).get("prima"))
                              for segmento in pareggio.values()]
    quota_media = None
    if quote_dopo_il_pareggio:
        quota_media = round(sum(quote_dopo_il_pareggio) / len(quote_dopo_il_pareggio), 2)
    return {
        "offerte": len(come_lista(decisione.get("offerte"))),
        "bonus_nominali_eur": offerte.get("bonus_nominali"),
        "offerte_accettate_attese": offerte.get("attese"),
        "kwh_condivisi_in_avanti_attesi": offerte.get("kwh_avanti_attesi"),
        "costo_listino_turno_eur": info.get("costo_listino"),
        "quota_media_pari_al_rivale": quota_media,
        "cassa_prevista_ai_prossimi_saldi_eur": _saldi_piano(obs, ctx or {}, decisione, info),
    }


def piani(obs: dict, par: dict | None, ctx: dict | None) -> dict:
    """Per ogni piano: la decisione del codice e i suoi numeri. Ripristina memoria e contesto anche in caso di
    errore.

    Ritorna {nome del piano: numeri} per i soli piani ammessi in questo turno (finale.piani_ammessi); un piano
    che non si riesce a calcolare viene saltato."""
    par_di_partenza = dict(par or {})
    snap = _dec._salva_stato_strategia(ctx)
    calcolati = {}
    try:
        for nome in finale.piani_ammessi(obs, ctx):
            try:
                decisione = strategia.decide(obs, {**par_di_partenza, "piano": nome}, ctx)
                calcolati[nome] = _numeri_del_piano(obs, ctx, decisione)
            except Exception:  # noqa: BLE001
                log.exception("stratega: piano %s non calcolato", nome)
    finally:
        _dec._ripristina_stato_strategia(ctx, snap)
    return calcolati


def atteso_reale(obs: dict, ctx: dict | None) -> dict:
    """Offerte attese contro accettate nel turno prima, ingressi e uscite per motivo."""
    ultimo_turno = come_dict(come_dict(obs.get("cer")).get("last_tick"))
    esiti = Counter(str(come_dict(offerta).get("esito")) for offerta in come_lista(ultimo_turno.get("offerte")))
    stato_finale = come_dict(come_dict(come_dict(ctx).get("stato")).get("finale"))
    # scritto da finale.offerte_finale a ogni turno: {tick: {"n": offerte fatte, "attese": accettazioni attese}}
    offerte_attese_per_tick = stato_finale.get("offerte_attese") or {}
    turno_prima = come_dict(offerte_attese_per_tick.get(int(numero(obs.get("tick"))) - 1))
    usciti = come_lista(ultimo_turno.get("usciti"))
    return {
        "offerte_fatte": turno_prima.get("n"), "accettate_attese": turno_prima.get("attese"),
        "accettate": esiti.get("accettata", 0), "rifiutate": esiti.get("rifiutata", 0),
        "entrati": len(come_lista(ultimo_turno.get("entrati"))),
        "usciti_per_motivo": dict(Counter(
            m if (m := str(come_dict(uscito).get("motivo"))) in MOTIVI_USCITA_NOTI else "altro"
            for uscito in usciti)),
    }


def _altre_cer(obs: dict, cer: dict) -> list[dict]:
    """Membri e fiducia di ogni concorrente."""
    altre = []
    for concorrente in come_lista(come_dict(obs.get("market")).get("cers"))[:ALTRE_CER_MAX]:
        concorrente = come_dict(concorrente)
        if concorrente.get("id") != cer.get("id"):
            altre.append({"id": concorrente.get("id"), "membri": concorrente.get("members"),
                          "fiducia": concorrente.get("fiducia")})
    return altre


def _e_un_codice(testo: str) -> bool:
    """True se il testo è fatto solo di lettere, cifre e trattini bassi."""
    return testo.replace("_", "").isalnum()


def riassunto(obs: dict, ctx: dict | None, calcolati: dict) -> dict:
    """Il messaggio per lo stratega: stato della CER, esito del turno prima e i piani calcolati (`calcolati`,
    da piani()). Solo numeri e codici (passa da solo_dati); le chiavi sono lunghe apposta, perché le legge il
    modello. strategia.decide deve essere già girata su questa osservazione."""
    info = come_dict(strategia.memoria.get("info"))
    note_finale = come_dict(info.get("finale"))
    cer = come_dict(obs.get("cer"))
    membri = [membro for membro in come_lista(cer.get("members")) if isinstance(membro, dict)]
    altre = _altre_cer(obs, cer)
    atteso_contro_reale = atteso_reale(obs, ctx)
    # il motivo d'uscita è un testo del server: resta solo se è un codice
    atteso_contro_reale["usciti_per_motivo"] = {
        motivo: quanti for motivo, quanti in atteso_contro_reale["usciti_per_motivo"].items() if _e_un_codice(motivo)}
    quote_per_segmento = {segmento: come_dict(quote).get("dopo")
                          for segmento, quote in come_dict(info.get("pareggio")).items()}
    parametri_attuali = {nome: valore for nome, valore in come_dict(info.get("parametri")).items()
                         if nome in PARAMETRI_MOSTRATI}
    return solo_dati({
        "turno": obs.get("tick"), "turni_totali": obs.get("n_ticks"),
        "cassa_eur": round(cassa_eur(obs), 2),
        "freno_di_cassa": note_finale.get("freno"),
        "membri_per_tipo": dict(Counter(str(membro.get("type")) for membro in membri)),
        "deficit_campana_kwh_fino_a_fine_anno": come_dict(info.get("offerte")).get("deficit_campana_kwh"),
        "quote_pari_al_rivale_per_segmento": quote_per_segmento,
        "atteso_contro_reale": atteso_contro_reale,
        "altre_cer": altre,
        "piani": calcolati,
        "parametri_attuali": parametri_attuali,
    })


async def scegli(obs: dict, ctx: dict | None, timeout_s: float, add_usage: Callable | None = None,
                 par: dict | None = None) -> dict:
    """Parametri scelti dallo stratega (il piano), già ripuliti. Solleva se l'LLM non risponde in tempo.

    Oltre ai parametri ritorna `motivazione`, `_fonte`, `piano_rifiutato` (se il modello ha scelto un piano non
    ammesso in questo turno) e `_piani` (offerte e saldi di ogni piano calcolato, per il diario)."""
    inizio = time.monotonic()
    calcolati = piani(obs, par, ctx)
    if not calcolati:
        raise RuntimeError("piani non calcolati")
    testo = json.dumps(riassunto(obs, ctx, calcolati), ensure_ascii=False)
    tempo_rimasto_s = timeout_s - (time.monotonic() - inizio)
    if tempo_rimasto_s < TEMPO_MINIMO_STRATEGA_S:
        raise TimeoutError(f"piani calcolati in {time.monotonic() - inizio:.1f}s, nessun tempo per lo stratega")
    scelta = await a_cascata(testo, tempo_rimasto_s, add_usage, compito=COMPITO)
    if scelta.get("piano") not in calcolati:   # piano non ammesso in questo turno: gioca quello del codice
        scelta["piano_rifiutato"] = scelta.get("piano")
        scelta["piano"] = finale.PIANO_BASE
    scelta["_piani"] = {nome: {"offerte": numeri.get("offerte"),
                               "saldi": numeri.get("cassa_prevista_ai_prossimi_saldi_eur")}
                        for nome, numeri in calcolati.items()}
    return scelta
