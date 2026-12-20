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


def _semaforo_del_turno(obs: dict, ctx: dict) -> dict:
    """Il semaforo di cassa già calcolato nel contesto; se manca o è vuoto si calcola adesso."""
    nel_contesto = ctx.get("semaforo")
    if isinstance(nel_contesto, dict) and nel_contesto:
        return nel_contesto
    return semaforo(obs, ctx)


def sociale(obs: dict, analisi, par: dict, ctx: dict) -> float:
    """Sociale puntuale (QUOTA_SOCIALE_BASE × incentivo maturato − già versato, per intero, entro lo spendibile
    senza rosso) e, all'ultimo turno, la cassa oltre SOCIALE_ULTIMO_MARGINE_EUR purché la cassa prevista dopo il
    saldo di dicembre resti sopra zero. Semaforo arancione/rosso o cassa sotto zero: solo il minimo legale.

    Ritorna euro arrotondati al centesimo; `analisi` e `par` non servono (la firma è quella comune alle
    politiche del sociale). Se il conto fallisce, il minimo legale."""
    try:
        obs = obs if isinstance(obs, dict) else {}
        ctx = ctx if isinstance(ctx, dict) else {}
        cfg = config.da_contesto(ctx)
        minimo = sociale_minimo(obs)
        da_inizio_anno = come_dict(come_dict(obs.get("cer")).get("year_to_date"))
        obiettivo = cfg.QUOTA_SOCIALE_BASE * numero(da_inizio_anno.get("incentivo_maturato"))
        ancora_da_versare = max(0.0, obiettivo - numero(da_inizio_anno.get("sociale")))
        semaforo_cassa = _semaforo_del_turno(obs, ctx)
        cassa = cassa_eur(obs)
        if semaforo_cassa.get("sociale_ammesso") == "minimo" or cassa < 0:
            return round(minimo, 2)
        # spendibile senza rosso = quanto si può versare oltre il minimo legale
        oltre_il_minimo = max(0.0, spendibile(obs, ctx, rosso=False))
        tetto = minimo + oltre_il_minimo
        sociale_eur = min(ancora_da_versare, tetto)
        if ultimo_turno(obs, ctx):
            # ultimo turno: tutta la cassa oltre il margine, purché dopo il saldo di dicembre resti sopra zero
            sociale_eur = max(sociale_eur, tetto)
        return round(max(minimo, sociale_eur), 2)
    except Exception:  # noqa: BLE001
        log.exception("cassa: sociale fallito")
        return round(sociale_minimo(obs if isinstance(obs, dict) else {}), 2)
