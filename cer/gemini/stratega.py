"""Stratega del turno (piano-manche-finale.md, sezione 10): il codice calcola i piani completi e già validi,
l'LLM ne sceglie uno e può alzare la permanenza. Solo con STRATEGIA=finale.

Sicurezza: il modello vede solo numeri e codici (consulta.solo_dati, nessun testo dal server) e risponde con uno
schema chiuso (piano fra quattro nomi, permanenza in un intervallo). La risposta passa da strategia.parametri e
poi da sicurezza.valida come ogni altra decisione: nessun piano può scendere sotto il pavimento di cassa.
Se l'LLM non risponde o sbaglia, turno.py gioca il piano del codice ("equilibrio") o l'ultima scelta valida.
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
from cer.strategia import finale
from cer.strategia.parametri import PIANI

from .consulta import a_cascata, solo_dati
from .gara import Compito

log = logging.getLogger("stratega")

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


class Scelta(BaseModel):
    piano: Literal["equilibrio", "presa", "difesa", "prudente"]
    motivazione: str = Field(max_length=300)


def _analizza(grezzo: dict) -> dict:
    if grezzo.get("piano") not in PIANI:
        raise ValueError("piano sconosciuto")
    # la permanenza resta quella del codice (1 € privati, 0,5 € imprese): nella prova del 20/12 Gemini l'ha portata
    # a 2,5 € dopo le uscite per offerta migliore, che dipendono dal listino dei rivali, e non ha fermato nessuno
    p = strategia.parametri({"piano": grezzo.get("piano")}, finale=True)
    p["motivazione"] = str(grezzo.get("motivazione", ""))[:300]
    return p


COMPITO = Compito(ISTRUZIONI, Scelta, _analizza)


def _saldi_piano(obs: dict, ctx: dict, d: dict, info: dict) -> list[float]:
    """Cassa base prevista ai prossimi due saldi con il listino del piano, meno le rate dei bonus attesi."""
    try:
        premi_giorno = numero(info.get("costo_listino")) / max(numero(info.get("giorni"), 1.0, 400.0, 4.0), 1.0)
        prev = previsione(obs, ctx, premi_giorno, numero(d.get("sociale_eur")), 0.0)
        bonus_attesi = sum(numero(x.get("bonus")) * numero(x.get("p")) for x in come_lista(come_dict(info.get("offerte")).get("scelti")))
        out = []
        for i, s in enumerate(come_lista(come_dict(prev).get("saldi"))[:2]):
            out.append(round(numero(come_dict(s).get("base"), -1e9, 1e9) - bonus_attesi * (i + 1) / 3))
        return out
    except Exception:  # noqa: BLE001
        return []


def piani(obs: dict, par: dict | None, ctx: dict | None) -> dict:
    """Per ogni piano: la decisione del codice e i suoi numeri. Lascia la memoria della strategia sul piano base."""
    base_par = dict(par or {})
    out = {}
    for nome in finale.piani_ammessi(obs, ctx):
        try:
            d = strategia.decide(obs, {**base_par, "piano": nome}, ctx)
            info = come_dict(strategia.memoria.get("info"))
            off = come_dict(info.get("offerte"))
            par_ = come_dict(info.get("pareggio"))
            quote = [numero(come_dict(v).get("dopo")) for v in par_.values()]
            out[nome] = {
                "offerte": len(come_lista(d.get("offerte"))),
                "bonus_nominali_eur": off.get("bonus_nominali"),
                "offerte_accettate_attese": off.get("attese"),
                "kwh_condivisi_in_avanti_attesi": off.get("kwh_avanti_attesi"),
                "costo_listino_turno_eur": info.get("costo_listino"),
                "quota_media_pari_al_rivale": round(sum(quote) / len(quote), 2) if quote else None,
                "cassa_prevista_ai_prossimi_saldi_eur": _saldi_piano(obs, ctx or {}, d, info),
            }
        except Exception:  # noqa: BLE001
            log.exception("stratega: piano %s non calcolato", nome)
    strategia.decide(obs, base_par, ctx)   # memoria e contesto tornano sul piano di partenza
    return out


def atteso_reale(obs: dict, ctx: dict | None) -> dict:
    """Offerte attese contro accettate nel turno prima, ingressi e uscite per motivo."""
    lt = come_dict(come_dict(obs.get("cer")).get("last_tick"))
    esiti = Counter(str(come_dict(o).get("esito")) for o in come_lista(lt.get("offerte")))
    mem = come_dict(come_dict(come_dict(ctx).get("stato")).get("finale")).get("offerte_attese") or {}
    prima = come_dict(mem.get(int(numero(obs.get("tick"))) - 1))
    return {
        "offerte_fatte": prima.get("n"), "accettate_attese": prima.get("attese"),
        "accettate": esiti.get("accettata", 0), "rifiutate": esiti.get("rifiutata", 0),
        "entrati": len(come_lista(lt.get("entrati"))),
        "usciti_per_motivo": dict(Counter(str(come_dict(u).get("motivo")) for u in come_lista(lt.get("usciti")))),
    }


def riassunto(obs: dict, ctx: dict | None, calcolati: dict) -> dict:
    info = come_dict(strategia.memoria.get("info"))
    fin = come_dict(info.get("finale"))
    cer = come_dict(obs.get("cer"))
    membri = [m for m in come_lista(cer.get("members")) if isinstance(m, dict)]
    altre = []
    for x in come_lista(come_dict(obs.get("market")).get("cers"))[:10]:
        x = come_dict(x)
        if x.get("id") != cer.get("id"):
            altre.append({"id": x.get("id"), "membri": x.get("members"), "fiducia": x.get("fiducia")})
    ar = atteso_reale(obs, ctx)
    ar["usciti_per_motivo"] = {k: v for k, v in ar["usciti_per_motivo"].items() if k.replace("_", "").isalnum()}
    return solo_dati({
        "turno": obs.get("tick"), "turni_totali": obs.get("n_ticks"),
        "cassa_eur": round(cassa_eur(obs), 2),
        "freno_di_cassa": fin.get("freno"),
        "membri_per_tipo": dict(Counter(str(m.get("type")) for m in membri)),
        "deficit_campana_kwh_fino_a_fine_anno": come_dict(info.get("offerte")).get("deficit_campana_kwh"),
        "quote_pari_al_rivale_per_segmento": {k: come_dict(v).get("dopo") for k, v in come_dict(info.get("pareggio")).items()},
        "atteso_contro_reale": ar,
        "altre_cer": altre,
        "piani": calcolati,
        "parametri_attuali": {k: v for k, v in come_dict(info.get("parametri")).items()
                              if k in ("piano", "permanenza_eur_mese", "permanenza_imprese_eur_mese")},
    })


async def scegli(obs: dict, ctx: dict | None, timeout_s: float, add_usage: Callable | None = None,
                 par: dict | None = None) -> dict:
    """Parametri scelti dallo stratega (piano e permanenza), già ripuliti. Solleva se l'LLM non risponde in tempo."""
    t0 = time.monotonic()
    calcolati = piani(obs, par, ctx)
    if not calcolati:
        raise RuntimeError("piani non calcolati")
    testo = json.dumps(riassunto(obs, ctx, calcolati), ensure_ascii=False)
    resto = timeout_s - (time.monotonic() - t0)
    if resto < 1.0:
        raise TimeoutError(f"piani calcolati in {time.monotonic() - t0:.1f}s, nessun tempo per lo stratega")
    p = await a_cascata(testo, resto, add_usage, compito=COMPITO)
    if p.get("piano") not in calcolati:   # piano non ammesso in questo turno: gioca quello del codice
        p["piano_rifiutato"] = p.get("piano")
        p["piano"] = finale.PIANO_BASE
    p["_piani"] = {k: {"offerte": v.get("offerte"), "saldi": v.get("cassa_prevista_ai_prossimi_saldi_eur")}
                   for k, v in calcolati.items()}
    return p
