"""Pacchetto E: storia del match, registro delle persone, fase, segnali S1-S5 e piano B. (Scheletro del passo 0.)"""
from __future__ import annotations

from datetime import date


def _data(x) -> date | None:
    try:
        return date.fromisoformat(str(x)[:10])
    except (TypeError, ValueError):
        return None


def aggiorna(obs: dict, ctx: dict) -> None:
    """Aggiorna storia e registro con l'osservazione e scrive in ctx: storia, registro, fase, apertura, segnali."""
    return None


def registra_decisione(obs: dict, decisione: dict, ctx: dict) -> None:
    """Ricorda la decisione inviata (offerte fatte, listino) per misurarne l'esito al turno dopo."""
    return None


def registro(ctx: dict) -> dict:
    """Registro delle persone: id -> {tipo, kwp, consumo_kwh, cer, libero_dal, offerte: [...], esiti: [...]}."""
    return (ctx or {}).get("registro") or {}


def mercato_aperto(obs: dict, ctx: dict) -> bool:
    """Senza storia: il mercato è aperto quando fra i candidati compare qualcuno con cer_attuale
    (membri di altre CER visibili), o quando tick_start è oltre la data del vincolo iniziale. Da completare in E."""
    return False


def fase_da_calendario(obs: dict, ctx: dict) -> str | None:
    """Stima della fase senza storia: preparazione prima che compaiano candidati di altre CER, finale
    nell'ultimo TURNI_FINALI_FRAZIONE dei turni, altrimenti None (la decide E con la storia)."""
    return None
