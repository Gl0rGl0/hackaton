"""Cassa della manche finale (piano, sezioni 7 e 8): fido usato all'apertura per i bonus alle aziende, poi cassa
prevista sopra zero, e un freno solo.

- Pavimento della cassa prevista per data (FIDO_PAVIMENTI): −4.000 € fino al saldo di fine marzo, −2.000 € fino a
  fine aprile, −1.000 € fino a fine maggio, poi zero.
- Due conti: scenario atteso (accettazione stimata + 0,2) sopra il pavimento; scenario peggiore (accettano tutti,
  acconto −30%) sopra −FIDO_PEGGIORE_EUR fino a FRENO_DOPO, poi sopra zero.
- Freno: cassa vera sotto −FRENO_CASSA_EUR, oppure sotto zero dopo FRENO_DOPO → niente bonus oltre la quota
  d'ingresso, niente campagne, sociale al minimo, listino che rientra.
Nessuna funzione solleva: con dati mancanti si torna a valori prudenti (budget zero).
"""
from __future__ import annotations

import logging
from datetime import date

from cer import config
from cer.cassa.comune import cassa_eur, data_mese_giorno, fido_eur
from cer.cassa.previsione import previsione
from cer.comuni import come_dict, come_lista, data, numero

log = logging.getLogger("cassa")

# Il freno scatta anche quando la cassa vera scende sotto questa quota del fido (col segno meno).
FRENO_QUOTA_FIDO = 0.85
# Un bonus si paga in tre rate, una a ognuno dei primi tre saldi mensili: sono i saldi che si guardano.
RATE_BONUS = 3
# Estremi entro cui si leggono un pavimento scritto nel .env e un saldo previsto, in euro.
PAVIMENTO_LETTO_MAX_EUR = 1e6
SALDO_LETTO_MAX_EUR = 1e9
# Le chiavi di un saldo della previsione che si riportano nel risultato di `margini`.
CHIAVI_SALDO = ("data", "base", "prudente")


def pavimenti(cfg: config.Config, anno: int) -> list[tuple[date, float]]:
    """I pavimenti di FIDO_PAVIMENTI ("MM-GG:euro,MM-GG:euro,...") nell'anno dato: [(fino al giorno, pavimento in
    euro, mai positivo)], in ordine di data. Le voci illeggibili si saltano."""
    scadenze = []
    for voce in str(cfg.FIDO_PAVIMENTI).split(","):
        if ":" not in voce:
            continue
        mese_giorno, importo = voce.split(":", 1)
        fino_al = data_mese_giorno(mese_giorno, anno)
        if fino_al is not None:
            importo_eur = numero(importo.replace(",", "."), -PAVIMENTO_LETTO_MAX_EUR, PAVIMENTO_LETTO_MAX_EUR)
            scadenze.append((fino_al, -abs(importo_eur)))
    return sorted(scadenze)


def pavimento(ctx, giorno: date | None) -> float:
    """Pavimento della cassa prevista nel giorno dato (dopo il saldo di quel mese vale il successivo)."""
    if giorno is None:
        return 0.0
    cfg = config.da_contesto(ctx)
    for fino_al, pavimento_eur in pavimenti(cfg, giorno.year):
        if giorno <= fino_al:
            return pavimento_eur
    return 0.0


def dopo_freno(ctx, giorno: date | None) -> bool:
    """True se `giorno` viene dopo FRENO_DOPO (di default fine maggio): da lì la cassa deve stare sopra zero."""
    cfg = config.da_contesto(ctx)
    if giorno is None:
        return False
    ultimo_giorno_col_fido = data_mese_giorno(cfg.FRENO_DOPO, giorno.year)
    return bool(ultimo_giorno_col_fido and giorno > ultimo_giorno_col_fido)


def peggiore(ctx, giorno: date | None) -> float:
    """Pavimento dello scenario peggiore: −FIDO_PEGGIORE_EUR fino a FRENO_DOPO, poi zero."""
    cfg = config.da_contesto(ctx)
    return 0.0 if dopo_freno(ctx, giorno) else -abs(cfg.FIDO_PEGGIORE_EUR)


def freno(obs: dict, ctx) -> bool:
    """Freno unico: cassa vera sotto −FRENO_CASSA_EUR, o sotto zero dopo FRENO_DOPO, o vicina al fido.
    Se il conto fallisce il freno è tirato."""
    try:
        cfg = config.da_contesto(ctx)
        cassa = cassa_eur(obs)
        oggi = data(come_dict(obs).get("tick_start"))
        if cassa < -abs(cfg.FRENO_CASSA_EUR) or cassa < -FRENO_QUOTA_FIDO * fido_eur(obs, ctx):
            return True
        return dopo_freno(ctx, oggi) and cassa < 0
    except Exception:  # noqa: BLE001
        log.exception("fido: freno fallito")
        return True


def _margini_per_scadenza(obs: dict, ctx: dict, saldi: list) -> tuple[list[float], list[float]]:
    """Per oggi e per ognuno dei primi tre saldi, quanto bonus nominale ci sta prima di toccare il pavimento:
    (margini dello scenario atteso, margini dello scenario peggiore), in euro.

    La rata di un bonus promesso oggi pesa 1/3 sul primo saldo, 2/3 sul secondo, 3/3 sul terzo: il margine di
    cassa di quel saldo, diviso per la frazione, dice quanto bonus nominale regge."""
    oggi = data(obs.get("tick_start"))
    cassa_oggi = cassa_eur(obs)
    fido_lim = -fido_eur(obs, ctx)
    # i bonus si pagano solo ai saldi: oggi basta non essere sotto
    margini_attesi = [cassa_oggi - max(fido_lim, pavimento(ctx, oggi))]
    margini_peggiori = [cassa_oggi - max(fido_lim, peggiore(ctx, oggi))]
    for numero_saldo, saldo in enumerate(saldi[:RATE_BONUS], start=1):
        giorno_saldo = data(saldo.get("data"))
        frazione_pagata = min(numero_saldo, RATE_BONUS) / RATE_BONUS
        cassa_base = numero(saldo.get("base"), -SALDO_LETTO_MAX_EUR, SALDO_LETTO_MAX_EUR)
        margini_attesi.append((cassa_base - max(fido_lim, pavimento(ctx, giorno_saldo))) / frazione_pagata)
        cassa_prudente = numero(saldo.get("prudente"), -SALDO_LETTO_MAX_EUR, SALDO_LETTO_MAX_EUR)
        margini_peggiori.append((cassa_prudente - max(fido_lim, peggiore(ctx, giorno_saldo))) / frazione_pagata)
    return margini_attesi, margini_peggiori


def margini(obs: dict, ctx, premi_giorno: float | None, sociale_turno: float | None,
            quota_imm: float | None = None) -> dict:
    """Quanto bonus nominale si può ancora impegnare in questo turno.
    {"atteso": eur di costo atteso (bonus × min(1, p+0,2)), "peggiore": eur nominali (tutti accettano, acconto
     −30%), "saldi": [...], "freno": bool}. Le rate di un bonus pesano 1/3, 2/3, 3/3 sui primi tre saldi.

    Col freno tirato, se mancano i saldi, o se il conto fallisce, i margini restano a zero."""
    esito = {"atteso": 0.0, "peggiore": 0.0, "saldi": [], "freno": True}
    try:
        obs = obs if isinstance(obs, dict) else {}
        ctx = ctx if isinstance(ctx, dict) else {}
        esito["freno"] = freno(obs, ctx)
        if esito["freno"]:
            return esito
        previsione_saldi = previsione(obs, ctx, premi_giorno, sociale_turno, 0.0, quota_imm=quota_imm)
        saldi = come_lista(come_dict(previsione_saldi).get("saldi"))
        if not saldi:
            return esito
        margini_attesi, margini_peggiori = _margini_per_scadenza(obs, ctx, saldi)
        esito.update({
            "atteso": round(max(0.0, min(margini_attesi)), 2),
            "peggiore": round(max(0.0, min(margini_peggiori)), 2),
            "saldi": [{chiave: saldo.get(chiave) for chiave in CHIAVI_SALDO} for saldo in saldi[:RATE_BONUS]],
        })
        return esito
    except Exception:  # noqa: BLE001
        log.exception("fido: margini falliti")
        return esito
