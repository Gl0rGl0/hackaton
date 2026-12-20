"""Sociale puntuale (USA_SOCIALE): la quota base dell'incentivo maturato per intero, entro lo spendibile senza
rosso; all'ultimo turno il rabbocco con la cassa oltre il margine (regola dell'utente del 19/12)."""
from __future__ import annotations

import logging

from cer import config
from cer.cassa.comune import cassa_eur, ultimo_turno
from cer.cassa.semaforo import semaforo, spendibile
from cer.comuni import come_dict, numero
from cer.sociale.minimo import sociale_minimo

log = logging.getLogger("cassa")


def sociale(obs: dict, a, par: dict, ctx: dict) -> float:
    """Sociale puntuale (QUOTA_SOCIALE_BASE × incentivo maturato − già versato, per intero, entro lo spendibile
    senza rosso) e, all'ultimo turno, la cassa oltre SOCIALE_ULTIMO_MARGINE_EUR purché la cassa prevista dopo il
    saldo di dicembre resti sopra zero. Semaforo arancione/rosso o cassa sotto zero: solo il minimo legale."""
    try:
        obs = obs if isinstance(obs, dict) else {}
        ctx = ctx if isinstance(ctx, dict) else {}
        cfg = config.da_contesto(ctx)
        minimo = sociale_minimo(obs)
        ytd = come_dict(come_dict(obs.get("cer")).get("year_to_date"))
        puntuale = max(0.0, cfg.QUOTA_SOCIALE_BASE * numero(ytd.get("incentivo_maturato")) - numero(ytd.get("sociale")))
        sem = ctx.get("semaforo") if isinstance(ctx.get("semaforo"), dict) and ctx.get("semaforo") else semaforo(obs, ctx)
        cassa0 = cassa_eur(obs)
        if sem.get("sociale_ammesso") == "minimo" or cassa0 < 0:
            return round(minimo, 2)
        # spendibile senza rosso = quanto si può versare oltre il minimo legale
        oltre = max(0.0, spendibile(obs, ctx, rosso=False))
        soc = min(puntuale, minimo + oltre)
        if ultimo_turno(obs, ctx):
            # ultimo turno: tutta la cassa oltre il margine, purché dopo il saldo di dicembre resti sopra zero
            soc = max(soc, minimo + oltre)
        return round(max(minimo, soc), 2)
    except Exception:  # noqa: BLE001
        log.exception("cassa: sociale fallito")
        return round(sociale_minimo(obs if isinstance(obs, dict) else {}), 2)
