"""Tetto ai premi del listino sull'acconto atteso e tagli del semaforo di cassa (USA_CRISI).
È la politica dei premi: PREMI_SU_ACCONTO e PREMI_SU_ACCONTO_INVERNO in config ne fissano il livello.

In breve: i premi che il listino pagherebbe in un mese si confrontano con un tetto, che è una quota dell'acconto
atteso nel mese (più stretta col semaforo arancione o rosso). Se i premi superano il tetto, le voci del listino
si scalano con un fattore cercato per bisezione, e ogni voce ha un pavimento sotto cui non scende in un turno.
Memoria fra un turno e l'altro in ctx["stato"]["cassa"]: "rosso_ultimo_tick" (ultimo turno in rosso),
"rosso_tagliato" (il taglio deciso dell'episodio di rosso è già stato fatto), "fermo_fino" (fino a che turno il
listino non può salire dopo un taglio rosso).
"""
from __future__ import annotations

import logging
from typing import Callable

from cer import config, mercato
from cer.cassa.comune import entrata_turno, giorni_mese, listino_obs, stato
from cer.cassa.semaforo import semaforo
from cer.comuni import CATEGORIE, come_lista, data, numero
from cer.osservazione.analisi import Analisi

log = logging.getLogger("cassa")

CANALI = ("immissione", "prelievo")
DECIMALI_LISTINO = 4            # le voci del listino (€/kWh) hanno quattro decimali
PASSI_BISEZIONE = 30            # dimezzamenti nella ricerca del fattore di scala
TOLLERANZA_EUR = 1e-6           # sotto questo una riduzione in euro conta come fatta
TURNI_LISTINO_FERMO = 3         # dopo un taglio rosso il listino non sale per questi turni
GIORNI_MESE_DI_RISERVA = 30     # giorni del mese se la data del turno non si legge
PRIMO_MESE_DOPO_INVERNO = 3     # gennaio e febbraio usano PREMI_SU_ACCONTO_INVERNO
TICK_MAX = 10000                # tetto di plausibilità del numero del turno
GIORNI_TURNO_MAX = 400.0        # tetto di plausibilità della durata di un turno

# Pavimento di una voce durante un taglio: (categoria, canale, fascia, valore attuale) -> minimo in €/kWh.
MinimoVoce = Callable[[str, str, int, float], float]


def _nessun_minimo(categoria: str, canale: str, fascia: int, valore: float) -> float:
    """Pavimento del taglio rosso: la voce può scendere fino a zero."""
    return 0.0


def _minimo_con_calo_massimo(listino_prima: dict, calo_massimo: float) -> MinimoVoce:
    """Pavimento dei tagli a passi: una voce non scende sotto (1 − calo_massimo) volte il valore che aveva nel
    listino del turno prima, e comunque non sale."""
    def minimo_voce(categoria: str, canale: str, fascia: int, valore: float) -> float:
        return min(valore, (1 - calo_massimo) * listino_prima[categoria][canale][fascia])
    return minimo_voce


def _copia_voci(listino: dict, categoria: str) -> dict:
    """Copia delle voci di una categoria: {"immissione": [...], "prelievo": [...]}."""
    return {canale: list(listino[categoria][canale]) for canale in CANALI}


def _scala_categoria(listino: dict, categoria: str, voci_originali: dict, fattore: float,
                     minimo_voce: MinimoVoce) -> None:
    """Scrive nel listino le voci originali della categoria moltiplicate per `fattore`, mai sotto il pavimento."""
    for canale in CANALI:
        listino[categoria][canale] = [
            round(max(valore * fattore, minimo_voce(categoria, canale, fascia, valore)), DECIMALI_LISTINO)
            for fascia, valore in enumerate(voci_originali[canale])]


def _riduci(listino: dict, membri: list, categorie, riduzione: float, minimo_voce: MinimoVoce) -> float:
    """Riduce il costo del listino di `riduzione` (per turno) scalando le voci delle categorie in ordine,
    mai sotto minimo_voce(categoria, canale, fascia, valore). Ritorna la riduzione ottenuta."""
    riduzione_fatta = 0.0
    for categoria in categorie:
        da_ridurre = riduzione - riduzione_fatta
        if da_ridurre <= TOLLERANZA_EUR:
            break
        voci_originali = _copia_voci(listino, categoria)
        costo_originale = mercato.costo_listino(listino, membri, categoria)

        def riduzione_con(fattore: float) -> float:
            """Scala la categoria e ritorna di quanto scende il suo costo rispetto all'originale."""
            _scala_categoria(listino, categoria, voci_originali, fattore, minimo_voce)
            return costo_originale - mercato.costo_listino(listino, membri, categoria)

        riduzione_massima = riduzione_con(0.0)
        if riduzione_massima <= da_ridurre + TOLLERANZA_EUR:
            riduzione_fatta += riduzione_massima   # non basta nemmeno il pavimento: si passa alla prossima
            continue
        # bisezione sul fattore di scala: si cerca il taglio più grande che non riduce più di quanto serve
        fattore_che_taglia_troppo, fattore_entro_il_bisogno = 0.0, 1.0
        for _ in range(PASSI_BISEZIONE):
            fattore_di_mezzo = (fattore_che_taglia_troppo + fattore_entro_il_bisogno) / 2
            if riduzione_con(fattore_di_mezzo) > da_ridurre:
                fattore_che_taglia_troppo = fattore_di_mezzo
            else:
                fattore_entro_il_bisogno = fattore_di_mezzo
        riduzione_fatta += riduzione_con(fattore_entro_il_bisogno)
    return riduzione_fatta


def _riduci_in_proporzione(listino: dict, membri: list, costo_obiettivo: float, minimo_voce: MinimoVoce) -> None:
    """Scala insieme le due categorie con lo stesso fattore, cercato per bisezione, in modo che il costo del
    listino per turno scenda a `costo_obiettivo`; ogni voce ha il suo pavimento. Se nemmeno con tutte le voci al
    pavimento il costo scende abbastanza, il listino resta al pavimento."""
    voci_originali = {categoria: _copia_voci(listino, categoria) for categoria in CATEGORIE}

    def costo_con(fattore: float) -> float:
        """Scala tutto il listino e ritorna il suo costo per turno."""
        for categoria in CATEGORIE:
            _scala_categoria(listino, categoria, voci_originali[categoria], fattore, minimo_voce)
        return mercato.costo_listino(listino, membri)

    if costo_con(0.0) < costo_obiettivo:
        fattore_che_taglia_abbastanza, fattore_che_taglia_poco = 0.0, 1.0
        for _ in range(PASSI_BISEZIONE):
            fattore_di_mezzo = (fattore_che_taglia_abbastanza + fattore_che_taglia_poco) / 2
            if costo_con(fattore_di_mezzo) > costo_obiettivo:
                fattore_che_taglia_poco = fattore_di_mezzo
            else:
                fattore_che_taglia_abbastanza = fattore_di_mezzo
        # resta il lato appena sopra l'obiettivo: dopo PASSI_BISEZIONE dimezzamenti la differenza è trascurabile
        costo_con(fattore_che_taglia_poco)


def tetto_premi(listino: dict, analisi: Analisi, obs: dict, membri, par: dict, ctx: dict, info: dict) -> None:
    """Tetto ai premi attesi sull'acconto atteso (B4) e tagli del semaforo. Usato se USA_CRISI.
    Modifica `listino` sul posto e scrive il resoconto in info["cassa_tetto"].
    Verde/giallo: premi del mese entro PREMI_SU_ACCONTO (o _INVERNO) dell'acconto, tagli max CALO_MAX_VOCE.
    Arancione: tetto per tornare sopra il pavimento entro due saldi, tagli max CALO_MAX_VOCE, prima non_impresa.
    Rosso: un solo taglio a CRISI_PREMI_ROSSO dell'acconto, imprese per ultime; poi listino fermo 3 turni."""
    try:
        _tetto_premi(listino, analisi, obs, membri, par, ctx, info)
    except Exception as e:  # noqa: BLE001
        log.exception("cassa: tetto_premi fallito")
        if isinstance(info, dict):
            info["cassa_tetto"] = {"errore": repr(e)[:120]}


def _listino_fermo(memoria: dict, tick: int, listino_prima: dict) -> bool:
    """Vero se dopo un taglio rosso il listino non può ancora salire (e c'è un listino del turno prima)."""
    ancora_fermo = int(numero(memoria.get("fermo_fino"), -1, TICK_MAX, -1)) >= tick
    return ancora_fermo and any(
        any(listino_prima[categoria][canale]) for categoria in CATEGORIE for canale in CANALI)


def _togli_gli_aumenti(listino: dict, listino_prima: dict) -> None:
    """Riporta ogni voce al valore del turno prima se era salita; i cali restano."""
    for categoria in CATEGORIE:
        for canale in CANALI:
            listino[categoria][canale] = [
                round(min(valore, valore_prima), DECIMALI_LISTINO)
                for valore, valore_prima in zip(listino[categoria][canale], listino_prima[categoria][canale])]


def _regola_del_livello(livello, semaforo_cassa: dict, cfg: config.Config, memoria: dict, tick: int,
                        listino_prima: dict, tetto_mese: float, acconto_mese: float,
                        costo_mese: float) -> tuple[float, MinimoVoce, str]:
    """Cosa chiede il livello del semaforo: (tetto ai premi del mese in €, pavimento per voce, azione per il
    diario). Aggiorna in memoria l'ultimo turno in rosso."""
    rosso_anche_prima = memoria.get("rosso_ultimo_tick") == tick - 1
    if livello == "rosso":
        memoria["rosso_ultimo_tick"] = tick
        tetto_mese = min(tetto_mese, cfg.CRISI_PREMI_ROSSO * acconto_mese)
        if not memoria.get("rosso_tagliato") or not rosso_anche_prima:
            # un solo taglio deciso per episodio di rosso; nei turni dopo, se serve ancora, tagli a passi
            return tetto_mese, _nessun_minimo, "taglio rosso"
        return tetto_mese, _minimo_con_calo_massimo(listino_prima, cfg.CALO_MAX_VOCE), "rosso, tagli a passi"
    if livello == "arancione":
        # margini = distanza dal pavimento di cassa ai prossimi saldi: il buco si recupera entro quel saldo
        buco_per_mese = [max(0.0, -margine) / (indice + 1)
                         for indice, margine in enumerate(come_lista(semaforo_cassa.get("margini")))]
        if buco_per_mese:
            tetto_mese = min(tetto_mese, max(0.0, costo_mese - max(buco_per_mese)))
        return tetto_mese, _minimo_con_calo_massimo(listino_prima, cfg.CALO_MAX_ARANCIONE), "tetto arancione"
    return tetto_mese, _minimo_con_calo_massimo(listino_prima, cfg.CALO_MAX_VOCE), "tetto verde"


def _tetto_premi(listino: dict, analisi: Analisi, obs: dict, membri, par: dict, ctx: dict, info: dict) -> None:
    cfg = config.da_contesto(ctx)
    memoria = stato(ctx)
    tick = int(numero(obs.get("tick"), 0, TICK_MAX))
    listino_prima = listino_obs(obs)
    resoconto = {}
    info["cassa_tetto"] = resoconto
    if _listino_fermo(memoria, tick, listino_prima):
        # dopo il taglio rosso nessun aumento, ma i cali di stagione restano possibili: con il listino bloccato
        # del tutto, in autunno i premi superavano l'acconto (ciclo chiuso, estate −35%: premi di dicembre 21.800 €
        # contro 7.400 € di acconto, cassa a fine anno −24.700 €)
        _togli_gli_aumenti(listino, listino_prima)
        resoconto["fermo"] = True

    # premi e acconto riportati a un mese intero, per confrontarli col tetto
    giorni_turno = max(numero(getattr(analisi, "giorni", 1.0), 1.0, GIORNI_TURNO_MAX, 1.0), 1.0)
    inizio_turno = data(obs.get("tick_start"))
    giorni_del_mese = giorni_mese(inizio_turno) if inizio_turno else GIORNI_MESE_DI_RISERVA
    acconto_mese = cfg.QUOTA_ACCONTO * entrata_turno(analisi) / giorni_turno * giorni_del_mese
    costo_turno = mercato.costo_listino(listino, membri)
    costo_mese = costo_turno / giorni_turno * giorni_del_mese
    semaforo_nel_contesto = ctx.get("semaforo")
    if isinstance(semaforo_nel_contesto, dict) and semaforo_nel_contesto:
        semaforo_cassa = semaforo_nel_contesto
    else:
        semaforo_cassa = semaforo(obs, ctx)
    livello = semaforo_cassa.get("livello", "verde")
    resoconto.update({"livello": livello, "acconto_mese": round(acconto_mese, 2),
                      "premi_mese_prima": round(costo_mese, 2)})
    if acconto_mese <= 0 or costo_turno <= 0:
        resoconto["azione"] = "nessun dato"
        return

    inverno = bool(inizio_turno and inizio_turno.month < PRIMO_MESE_DOPO_INVERNO) or ctx.get("fase") == "presa"
    tetto_mese = (cfg.PREMI_SU_ACCONTO_INVERNO if inverno else cfg.PREMI_SU_ACCONTO) * acconto_mese
    tetto_mese, minimo_voce, azione = _regola_del_livello(
        livello, semaforo_cassa, cfg, memoria, tick, listino_prima, tetto_mese, acconto_mese, costo_mese)
    resoconto["azione"] = azione
    if livello != "rosso":
        memoria["rosso_tagliato"] = False
    resoconto["tetto_mese"] = round(tetto_mese, 2)
    if costo_mese <= tetto_mese:
        return

    if azione == "taglio rosso":  # il listino resta fermo (solo cali) solo dopo un taglio vero
        memoria["fermo_fino"] = tick + TURNI_LISTINO_FERMO
        memoria["rosso_tagliato"] = True
    riduzione_turno = (costo_mese - tetto_mese) / giorni_del_mese * giorni_turno
    if livello in ("rosso", "arancione"):
        # una categoria alla volta: prima non_impresa, le imprese per ultime
        _riduci(listino, membri, list(CATEGORIE), riduzione_turno, minimo_voce)
    else:
        # verde/giallo: proporzionale sulle due categorie, con il limite di calo per voce
        _riduci_in_proporzione(listino, membri, costo_turno - riduzione_turno, minimo_voce)
    resoconto["premi_mese_dopo"] = round(mercato.costo_listino(listino, membri) / giorni_turno * giorni_del_mese, 2)
