"""Tetto ai premi del listino sull'acconto atteso e tagli del semaforo di cassa (USA_CRISI).
È la politica dei premi: PREMI_SU_ACCONTO e PREMI_SU_ACCONTO_INVERNO in config ne fissano il livello."""
from __future__ import annotations

import logging

from cer import config
from cer.cassa.comune import entrata_turno, giorni_mese, listino_obs, stato
from cer.cassa.semaforo import semaforo
from cer.comuni import CATEGORIE, _l, data, numero

log = logging.getLogger("cassa")


def _riduci(listino, membri, cats, riduzione, minimo_voce) -> float:
    """Riduce il costo del listino di `riduzione` (per turno) scalando le voci delle categorie in ordine,
    mai sotto minimo_voce(cat, chiave, f, valore). Ritorna la riduzione ottenuta."""
    from cer import strategia
    fatta = 0.0
    for cat in cats:
        resto = riduzione - fatta
        if resto <= 1e-6:
            break
        orig = {k: list(listino[cat][k]) for k in ("immissione", "prelievo")}
        c0 = strategia.costo_listino(listino, membri, cat)

        def applica(fatt):
            for k in ("immissione", "prelievo"):
                listino[cat][k] = [round(max(v * fatt, minimo_voce(cat, k, f, v)), 4) for f, v in enumerate(orig[k])]
            return c0 - strategia.costo_listino(listino, membri, cat)

        if applica(0.0) <= resto + 1e-6:
            fatta += c0 - strategia.costo_listino(listino, membri, cat)
            continue
        lo, hi = 0.0, 1.0
        for _ in range(30):
            mid = (lo + hi) / 2
            if applica(mid) > resto:
                lo = mid
            else:
                hi = mid
        fatta += applica(hi)
    return fatta


def tetto_premi(listino: dict, a, obs: dict, membri, par: dict, ctx: dict, info: dict) -> None:
    """Tetto ai premi attesi sull'acconto atteso (B4) e tagli del semaforo. Usato se USA_CRISI.
    Verde/giallo: premi del mese entro PREMI_SU_ACCONTO (o _INVERNO) dell'acconto, tagli max CALO_MAX_VOCE.
    Arancione: tetto per tornare sopra il pavimento entro due saldi, tagli max CALO_MAX_VOCE, prima non_impresa.
    Rosso: un solo taglio a CRISI_PREMI_ROSSO dell'acconto, imprese per ultime; poi listino fermo 3 turni."""
    try:
        _tetto_premi(listino, a, obs, membri, par, ctx, info)
    except Exception as e:  # noqa: BLE001
        log.exception("cassa: tetto_premi fallito")
        if isinstance(info, dict):
            info["cassa_tetto"] = {"errore": repr(e)[:120]}


def _tetto_premi(listino, a, obs, membri, par, ctx, info) -> None:
    from cer import strategia
    cfg = config.da_contesto(ctx)
    st = stato(ctx)
    tick = int(numero(obs.get("tick"), 0, 10000))
    prima = listino_obs(obs)
    out = {}
    info["cassa_tetto"] = out
    fermo = int(numero(st.get("fermo_fino"), -1, 10000, -1)) >= tick and any(
        any(prima[c][k]) for c in CATEGORIE for k in ("immissione", "prelievo"))
    if fermo:
        # dopo il taglio rosso nessun aumento, ma i cali di stagione restano possibili: con il listino bloccato
        # del tutto, in autunno i premi superavano l'acconto (ciclo chiuso, estate −35%: premi di dicembre 21.800 €
        # contro 7.400 € di acconto, cassa a fine anno −24.700 €)
        for c in CATEGORIE:
            for k in ("immissione", "prelievo"):
                listino[c][k] = [round(min(v, o), 4) for v, o in zip(listino[c][k], prima[c][k])]
        out["fermo"] = True
    giorni = max(numero(getattr(a, "giorni", 1.0), 1.0, 400.0, 1.0), 1.0)
    ts = data(obs.get("tick_start"))
    gm = giorni_mese(ts) if ts else 30
    acconto = cfg.QUOTA_ACCONTO * entrata_turno(a) / giorni * gm
    costo = strategia.costo_listino(listino, membri)
    costo_mese = costo / giorni * gm
    sem = ctx.get("semaforo") if isinstance(ctx.get("semaforo"), dict) and ctx.get("semaforo") else semaforo(obs, ctx)
    livello = sem.get("livello", "verde")
    out.update({"livello": livello, "acconto_mese": round(acconto, 2), "premi_mese_prima": round(costo_mese, 2)})
    if acconto <= 0 or costo <= 0:
        out["azione"] = "nessun dato"
        return
    inverno = bool(ts and ts.month < 3) or ctx.get("fase") == "presa"
    tetto = (cfg.PREMI_SU_ACCONTO_INVERNO if inverno else cfg.PREMI_SU_ACCONTO) * acconto
    passo = lambda c, k, f, v: min(v, (1 - cfg.CALO_MAX_VOCE) * prima[c][k][f])  # noqa: E731
    ordine = list(CATEGORIE)  # verde/giallo: tutte insieme (prima non_impresa poi impresa a pari passo)
    rosso_prima = st.get("rosso_ultimo_tick") == tick - 1
    if livello == "rosso":
        st["rosso_ultimo_tick"] = tick
        tetto = min(tetto, cfg.CRISI_PREMI_ROSSO * acconto)
        if not st.get("rosso_tagliato") or not rosso_prima:
            # un solo taglio deciso per episodio di rosso; nei turni dopo, se serve ancora, tagli a passi
            passo = lambda c, k, f, v: 0.0  # noqa: E731
            out["azione"] = "taglio rosso"
        else:
            out["azione"] = "rosso, tagli a passi"
    elif livello == "arancione":
        passo = lambda c, k, f, v: min(v, (1 - cfg.CALO_MAX_ARANCIONE) * prima[c][k][f])  # noqa: E731
        deficit = [max(0.0, -m) / (i + 1) for i, m in enumerate(_l(sem.get("margini")))]
        if deficit:
            tetto = min(tetto, max(0.0, costo_mese - max(deficit)))
        out["azione"] = "tetto arancione"
    else:
        out["azione"] = "tetto verde"
    if livello != "rosso":
        st["rosso_tagliato"] = False
    out["tetto_mese"] = round(tetto, 2)
    if costo_mese <= tetto:
        return
    if out.get("azione") == "taglio rosso":  # il listino resta fermo (solo cali) solo dopo un taglio vero
        st["fermo_fino"] = tick + 3
        st["rosso_tagliato"] = True
    riduzione = (costo_mese - tetto) / gm * giorni
    if livello in ("rosso", "arancione"):
        _riduci(listino, membri, ordine, riduzione, passo)
    else:
        # proporzionale sulle due categorie, con il limite di calo per voce
        f_lo, f_hi = 0.0, 1.0
        orig = {c: {k: list(listino[c][k]) for k in ("immissione", "prelievo")} for c in CATEGORIE}

        def applica(fatt):
            for c in CATEGORIE:
                for k in ("immissione", "prelievo"):
                    listino[c][k] = [round(max(v * fatt, passo(c, k, f, v)), 4) for f, v in enumerate(orig[c][k])]
            return strategia.costo_listino(listino, membri)

        if applica(0.0) < costo - riduzione:
            for _ in range(30):
                mid = (f_lo + f_hi) / 2
                if applica(mid) > costo - riduzione:
                    f_hi = mid
                else:
                    f_lo = mid
            applica(f_hi)
    out["premi_mese_dopo"] = round(strategia.costo_listino(listino, membri) / giorni * gm, 2)
