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

import calendar
import logging
from datetime import date

from cer import config
from cer.cassa.comune import cassa_eur, fido_eur
from cer.cassa.previsione import previsione
from cer.comuni import come_dict, come_lista, data, numero

log = logging.getLogger("cassa")


def _data_md(md: str, anno: int) -> date | None:
    try:
        m, g = (int(x) for x in str(md).strip().split("-")[:2])
        return date(anno, m, min(g, calendar.monthrange(anno, m)[1]))
    except (TypeError, ValueError):
        return None


def pavimenti(cfg: config.Config, anno: int) -> list[tuple[date, float]]:
    out = []
    for voce in str(cfg.FIDO_PAVIMENTI).split(","):
        if ":" not in voce:
            continue
        md, v = voce.split(":", 1)
        d = _data_md(md, anno)
        if d is not None:
            out.append((d, -abs(numero(v.replace(",", "."), -1e6, 1e6))))
    return sorted(out)


def pavimento(ctx, giorno: date | None) -> float:
    """Pavimento della cassa prevista nel giorno dato (dopo il saldo di quel mese vale il successivo)."""
    if giorno is None:
        return 0.0
    cfg = config.da_contesto(ctx)
    for d, v in pavimenti(cfg, giorno.year):
        if giorno <= d:
            return v
    return 0.0


def dopo_freno(ctx, giorno: date | None) -> bool:
    cfg = config.da_contesto(ctx)
    if giorno is None:
        return False
    lim = _data_md(cfg.FRENO_DOPO, giorno.year)
    return bool(lim and giorno > lim)


def peggiore(ctx, giorno: date | None) -> float:
    """Pavimento dello scenario peggiore: −FIDO_PEGGIORE_EUR fino a FRENO_DOPO, poi zero."""
    cfg = config.da_contesto(ctx)
    return 0.0 if dopo_freno(ctx, giorno) else -abs(cfg.FIDO_PEGGIORE_EUR)


def freno(obs: dict, ctx) -> bool:
    """Freno unico: cassa vera sotto −FRENO_CASSA_EUR, o sotto zero dopo FRENO_DOPO, o vicina al fido."""
    try:
        cfg = config.da_contesto(ctx)
        c = cassa_eur(obs)
        g = data(come_dict(obs).get("tick_start"))
        if c < -abs(cfg.FRENO_CASSA_EUR) or c < -0.85 * fido_eur(obs, ctx):
            return True
        return dopo_freno(ctx, g) and c < 0
    except Exception:  # noqa: BLE001
        log.exception("fido: freno fallito")
        return True


def margini(obs: dict, ctx, premi_giorno: float | None, sociale_turno: float | None) -> dict:
    """Quanto bonus nominale si può ancora impegnare in questo turno.
    {"atteso": eur di costo atteso (bonus × min(1, p+0,2)), "peggiore": eur nominali (tutti accettano, acconto
     −30%), "saldi": [...], "freno": bool}. Le rate di un bonus pesano 1/3, 2/3, 3/3 sui primi tre saldi."""
    out = {"atteso": 0.0, "peggiore": 0.0, "saldi": [], "freno": True}
    try:
        obs = obs if isinstance(obs, dict) else {}
        ctx = ctx if isinstance(ctx, dict) else {}
        out["freno"] = freno(obs, ctx)
        if out["freno"]:
            return out
        prev = previsione(obs, ctx, premi_giorno, sociale_turno, 0.0)
        saldi = come_lista(come_dict(prev).get("saldi"))
        oggi = data(obs.get("tick_start"))
        c0 = cassa_eur(obs)
        att = [c0 - pavimento(ctx, oggi)]          # i bonus si pagano solo ai saldi: oggi basta non essere sotto
        peg = [c0 - peggiore(ctx, oggi)]
        for i, s in enumerate(saldi[:3], start=1):
            g = data(s.get("data"))
            frazione = min(i, 3) / 3
            att.append((numero(s.get("base"), -1e9, 1e9) - pavimento(ctx, g)) / frazione)
            peg.append((numero(s.get("prudente"), -1e9, 1e9) - peggiore(ctx, g)) / frazione)
        out.update({"atteso": round(max(0.0, min(att)), 2), "peggiore": round(max(0.0, min(peg)), 2),
                    "saldi": [{k: s.get(k) for k in ("data", "base", "prudente")} for s in saldi[:3]]})
        return out
    except Exception:  # noqa: BLE001
        log.exception("fido: margini falliti")
        return out
