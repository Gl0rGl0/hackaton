"""Listino di base (manche 1): prezzo per fascia = k × tariffa × valore marginale del kWh, mai sopra quello che
il kWh condiviso rende; k scelto per categoria massimizzando il margine atteso con la probabilità che ogni membro
resti (confronto col listino delle altre CER): è qui che sta la retention. Poi l'ammorbidimento (calo massimo
per turno) e i tetti di spesa (quota dell'incentivo atteso, cassa, regola del 55% per le imprese).

Parole usate qui: il *tetto di fascia* è il prezzo più alto che ha senso pagare in una fascia (tariffa × valore
marginale, entro il massimo dell'arena); *k* è la quota di quel tetto che si paga davvero, una per categoria e
per canale (immissione, prelievo).
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from cer import config
from cer.cassa.disponibile import disponibile
from cer.comuni import CATEGORIE, FASCE, come_dict, come_lista, limite, numero
from cer.mercato import (CANALI, GIORNI_MESE, LISTINO_MAX_DEFAULT, ORIZZONTE_MAX, costo_listino, listini_concorrenti,
                         valore_listino)
from cer.osservazione.analisi import FASCE_DI_GIORNO, Analisi

# ---- retention: probabilità che un membro resti, dal confronto col miglior concorrente ----
MARGINE_RETENTION = 1.15        # per restare (stima) serve valere almeno il 15% più del concorrente
P_RESTA_SICURO, P_RESTA_MIN = 0.97, 0.15
ESPONENTE_RETENTION = 3         # sotto il margine la probabilità scende col cubo del rapporto dei valori
P_RESTA_A_RISCHIO = 0.9         # sotto questa probabilità un membro che rende è segnato "a rischio"
VALORE_TRASCURABILE_EUR = 1e-6

# ---- scelta di k ----
PASSI_K = 20                    # k si prova su 21 valori equidistanti fra il minimo e il massimo
K_MAX_BASE, K_MAX_PER_AGGRESSIVITA = 0.55, 0.35   # k massimo = 0,55 + 0,35 × aggressività
SOGLIA_AGGRESSIVO = 0.5
K_MIN_IMMISSIONE_AGGRESSIVO, K_MIN_IMMISSIONE_PRUDENTE = 0.35, 0.2
K_MIN_PRELIEVO_CONSUMATORI = 0.5  # nella fase "consumatori" il prelievo si paga almeno a metà del tetto
KWH_MINIMI_NEL_CANALE = 0.5     # un membro entra nel conto di un canale solo se ci muove almeno questi kWh
MIGLIORIA_MINIMA_EUR = 1e-9     # un k più alto vince solo se migliora davvero il margine

# ---- fase "consumatori" ----
MARGINALE_PRELIEVO_FASE_CONSUMATORI = 0.15  # con "auto": parte quando di giorno il prelievo in più è condiviso
RIDUZIONE_PRELIEVO_FASE_PRODUTTORI = 0.3    # nella fase "produttori" il tetto del prelievo si riduce al 30%

# ---- stabilità e tetti di spesa ----
CALO_MAX_LISTINO = 0.75         # nuovo prezzo >= 75% del precedente (prima dei tetti di spesa)
QUOTA_INCENTIVO_BASE, QUOTA_INCENTIVO_PER_AGGRESSIVITA = 0.6, 0.25  # parte dell'incentivo atteso girata ai membri
QUOTA_CASSA_BASE, QUOTA_CASSA_PER_AGGRESSIVITA = 0.15, 0.15         # parte della cassa disponibile spesa in un turno
SOGLIA_CONDIVISIONE = 0.55      # regola del 55% sui premi alle imprese (vedi _tetto_premi_imprese)
TETTO_IMPRESE_SICUREZZA = 0.85  # ci si ferma all'85% del tetto delle imprese
SPAZIO_IMPRESE_SU_MEDIA_MAX = 1.5  # finale: in un turno al più 1,5 volte lo spazio medio dei turni che restano


# ------------------------------------------------------------------ scelta di k

def _probabilita_che_resti(valore_nostro: float, valore_concorrente: float, bloccato: bool) -> float:
    """Stima della probabilità che il membro resti con noi al prossimo turno: sicura se è bloccato dal vincolo o
    se da noi prende almeno MARGINE_RETENTION volte quello che prenderebbe dal miglior concorrente, poi scende."""
    soglia_sicura = MARGINE_RETENTION * valore_concorrente
    if bloccato or valore_concorrente <= VALORE_TRASCURABILE_EUR or valore_nostro >= soglia_sicura:
        return P_RESTA_SICURO
    rapporto = max(valore_nostro, 0.0) / (MARGINE_RETENTION * valore_concorrente)
    return max(P_RESTA_MIN, P_RESTA_SICURO * rapporto ** ESPONENTE_RETENTION)


@dataclass
class _MembroNelCanale:
    """Quello che serve di un membro per valutare un prezzo su un canale, e che non dipende da k."""
    id: str
    kwh: list[float]                   # kWh per fascia del membro nel canale
    premio_altro_canale: float         # € che il listino gli paga già sull'altro canale
    valore_miglior_concorrente: float  # € che prenderebbe nel turno dal concorrente che lo paga di più
    bloccato: bool


def _scegli_k(membri, categoria: str, canale: str, tetti_fascia: list[float], listino: dict, concorrenti,
              permanenza: float, analisi: Analisi, k_max: float, k_min: float = 0.0,
              peso_incentivo: float = 0.0) -> tuple[float, list[str]]:
    """(k, membri a rischio): il k in [k_min, k_max] che massimizza il margine atteso della categoria su questo
    canale, e gli id dei membri che con quel k rendono ma potrebbero uscire.
    Il margine di un membro è quello che il suo kWh condiviso rende meno il premio che gli paghiamo; questo turno
    il membro c'è comunque, dal prossimo resta con la probabilità stimata dal confronto coi concorrenti."""
    altro_canale = "prelievo" if canale == "immissione" else "immissione"
    mesi = analisi.giorni / GIORNI_MESE
    gruppo = [membro for membro in membri
              if membro["categoria"] == categoria and sum(membro[canale]) > KWH_MINIMI_NEL_CANALE]
    if max(tetti_fascia) <= VALORE_TRASCURABILE_EUR:
        return k_min, []
    if not gruppo:  # nessun dato (primo turno): via di mezzo
        return (k_min + k_max) / 2 if canale == "immissione" else k_min, []

    membri_nel_canale = []
    for membro in gruppo:
        premio_altro_canale = sum(listino[categoria][altro_canale][fascia] * membro[altro_canale][fascia]
                                  for fascia in range(FASCE))
        valore_miglior_concorrente = max(
            (valore_listino(listino_concorrente, categoria, membro["immissione"], membro["prelievo"])
             + permanenza_concorrente[categoria] * mesi
             for _, listino_concorrente, permanenza_concorrente in concorrenti), default=0.0)
        membri_nel_canale.append(_MembroNelCanale(membro["id"], membro[canale], premio_altro_canale,
                                                  valore_miglior_concorrente, membro["bloccato"]))

    turni_contati = min(analisi.turni_rimasti, ORIZZONTE_MAX)
    # il kWh condiviso vale la tariffa più un peso per il punteggio incentivo (20% del totale)
    valore_kwh_condiviso = analisi.tariffa * (1 + peso_incentivo)
    marginale = analisi.marginale_immissione if canale == "immissione" else analisi.marginale_prelievo
    k_migliore, a_rischio_migliore, margine_migliore = k_min, [], -math.inf
    for passo in range(PASSI_K + 1):
        k = k_min + (k_max - k_min) * passo / PASSI_K
        prezzi = [k * tetto for tetto in tetti_fascia]
        margine_categoria, a_rischio = 0.0, []
        for membro in membri_nel_canale:
            premio_canale = sum(prezzi[fascia] * membro.kwh[fascia] for fascia in range(FASCE))
            valore_nostro = premio_canale + membro.premio_altro_canale + permanenza * mesi
            margine = sum((valore_kwh_condiviso * marginale[fascia] - prezzi[fascia]) * membro.kwh[fascia]
                          for fascia in range(FASCE))
            p_resta = _probabilita_che_resti(valore_nostro, membro.valore_miglior_concorrente, membro.bloccato)
            # questo turno il membro c'è comunque; dal prossimo resta con probabilità p_resta
            margine_categoria += margine + p_resta * margine * (turni_contati - 1)
            if p_resta < P_RESTA_A_RISCHIO and margine > 0:
                a_rischio.append(membro.id)
        if margine_categoria > margine_migliore + MIGLIORIA_MINIMA_EUR:
            margine_migliore, k_migliore, a_rischio_migliore = margine_categoria, k, a_rischio
    return k_migliore, a_rischio_migliore


# ------------------------------------------------------------------ listino

def _fase_consumatori(analisi: Analisi, par: dict) -> bool:
    """La fase in cui conviene pagare il prelievo: chiesta dai parametri, oppure ("auto") quando di giorno un
    kWh prelevato in più è già condiviso in misura sufficiente."""
    if par["fase"] == "consumatori":
        return True
    marginale_di_giorno = sum(analisi.marginale_prelievo[fascia] for fascia in FASCE_DI_GIORNO) / len(FASCE_DI_GIORNO)
    return par["fase"] == "auto" and marginale_di_giorno > MARGINALE_PRELIEVO_FASE_CONSUMATORI


def costruisci_listino(analisi: Analisi, obs, membri, par, ctx: dict | None = None) -> tuple[dict, dict]:
    """(listino, info): per ogni categoria e canale, prezzo per fascia = k × tetto di fascia, con k scelto da
    _scegli_k. info: k scelti ("k_imm", "k_pre"), membri "a_rischio" di uscire e "fase2" (fase consumatori)."""
    cfg = config.da_contesto(ctx)
    if cfg.USA_APERTURA or cfg.USA_METEO:
        # C3 media mobile dei valori marginali, C2 scenari meteo (copia dell'analisi, l'originale resta)
        from cer.listino import prezzi
        analisi = prezzi.marginali_listino(analisi, membri, ctx)
    listino_max = numero(limite(obs, "listino_max_eur_kwh", LISTINO_MAX_DEFAULT))
    aggressivita = par["aggressivita"]
    k_max = K_MAX_BASE + K_MAX_PER_AGGRESSIVITA * aggressivita  # mai oltre il 90% di quello che il kWh condiviso rende
    tetti_immissione = [min(listino_max, analisi.tariffa * analisi.marginale_immissione[fascia])
                        for fascia in range(FASCE)]
    tetti_prelievo = [min(listino_max, analisi.tariffa * analisi.marginale_prelievo[fascia])
                      for fascia in range(FASCE)]

    fase_consumatori = _fase_consumatori(analisi, par)
    if par["fase"] == "produttori":
        tetti_prelievo = [tetto * RIDUZIONE_PRELIEVO_FASE_PRODUTTORI for tetto in tetti_prelievo]

    listino = {categoria: {"immissione": [0.0] * FASCE, "prelievo": [0.0] * FASCE} for categoria in CATEGORIE}
    concorrenti = listini_concorrenti(obs, come_dict(obs.get("cer")).get("id"))
    permanenza = par["permanenza_eur_mese"]
    info = {"k_imm": {}, "k_pre": {}, "a_rischio": [], "fase2": fase_consumatori}
    k_min_immissione = K_MIN_IMMISSIONE_AGGRESSIVO if aggressivita >= SOGLIA_AGGRESSIVO else K_MIN_IMMISSIONE_PRUDENTE
    k_min_prelievo = K_MIN_PRELIEVO_CONSUMATORI if fase_consumatori else 0.0
    # prima l'immissione di tutte le categorie, poi il prelievo: il prelievo si sceglie sapendo già quanto
    # l'immissione paga al membro
    for canale, tetti_fascia, k_min, chiave_info in (("immissione", tetti_immissione, k_min_immissione, "k_imm"),
                                                    ("prelievo", tetti_prelievo, k_min_prelievo, "k_pre")):
        for categoria in CATEGORIE:
            k, a_rischio = _scegli_k(membri, categoria, canale, tetti_fascia, listino, concorrenti, permanenza,
                                     analisi, k_max, k_min=k_min, peso_incentivo=par["peso_incentivo"])
            listino[categoria][canale] = [round(k * tetto, 4) for tetto in tetti_fascia]
            info[chiave_info][categoria] = round(k, 3)
            info["a_rischio"] += a_rischio
    return listino, info


def ammorbidisci(listino, obs) -> None:
    """Il listino non scende più del 25% a turno (salvo i tetti dopo): tagli bruschi costano fiducia."""
    listino_giocato = come_dict(come_dict(obs.get("cer")).get("listino"))
    listino_max = numero(limite(obs, "listino_max_eur_kwh", LISTINO_MAX_DEFAULT))
    for categoria in CATEGORIE:
        for canale in CANALI:
            prezzi_giocati = (come_lista(come_dict(listino_giocato.get(categoria)).get(canale)) + [0.0] * FASCE)[:FASCE]
            listino[categoria][canale] = [
                round(min(listino_max, max(prezzo, CALO_MAX_LISTINO * numero(prezzo_giocato, 0, listino_max))), 4)
                for prezzo, prezzo_giocato in zip(listino[categoria][canale], prezzi_giocati)]


# ------------------------------------------------------------------ tetti di spesa

def _scala(listino, categoria: str, fattore: float) -> None:
    """Moltiplica per `fattore` tutti i prezzi della categoria, sul posto."""
    for canale in CANALI:
        listino[categoria][canale] = [round(prezzo * fattore, 4) for prezzo in listino[categoria][canale]]


def _applica_tetto_di_spesa(listino, obs, membri, par, costo_permanenza: float, info: dict, entrata_attesa: float,
                            disponibile_eur: float | None, quota_max: float | None,
                            ctx: dict | None = None) -> None:
    """Se il listino costa più del tetto del turno, tutti i prezzi scendono in proporzione. Il tetto è il minore
    fra una quota dell'incentivo atteso e l'entrata che resta dopo la permanenza più una parte della cassa."""
    aggressivita = par["aggressivita"]
    quota_incentivo = QUOTA_INCENTIVO_BASE + QUOTA_INCENTIVO_PER_AGGRESSIVITA * aggressivita
    if quota_max is not None:
        quota_incentivo = min(quota_incentivo, quota_max)
    oltre_l_entrata = max(0.0, disponibile(obs, ctx) if disponibile_eur is None else disponibile_eur)
    cassa_del_turno = oltre_l_entrata * (QUOTA_CASSA_BASE + QUOTA_CASSA_PER_AGGRESSIVITA * aggressivita)
    tetto = max(0.0, min(quota_incentivo * entrata_attesa, entrata_attesa - costo_permanenza + cassa_del_turno))
    costo = costo_listino(listino, membri)
    info["entrata_attesa"] = round(entrata_attesa, 2)
    if costo > tetto and costo > 0:
        fattore = tetto / costo
        for categoria in CATEGORIE:
            _scala(listino, categoria, fattore)
        info["tetto_spesa"] = round(fattore, 3)


def _tetto_premi_imprese(incentivo: float, immessa_kwh: float, condivisa_kwh: float) -> float:
    """Regola del 55%: alle imprese si può pagare fino a incentivo × min(1, 0,55 × immessa / condivisa)."""
    if condivisa_kwh > 0:
        return incentivo * min(1.0, SOGLIA_CONDIVISIONE * immessa_kwh / condivisa_kwh)
    return incentivo


def _applica_tetto_imprese(listino, analisi: Analisi, obs, membri, info: dict, entrata_attesa: float,
                           sull_anno: bool) -> None:
    """Se i premi alle imprese del turno superano lo spazio rimasto sotto il tetto del 55% (verificato a fine
    anno), i prezzi delle imprese scendono in proporzione."""
    da_inizio_anno = come_dict(come_dict(obs.get("cer")).get("year_to_date"))
    incentivo = numero(da_inizio_anno.get("incentivo_maturato")) + entrata_attesa
    immessa_kwh = numero(da_inizio_anno.get("energia_immessa_kwh")) + sum(analisi.immessa_per_fascia)
    condivisa_kwh = numero(da_inizio_anno.get("energia_condivisa_kwh")) + sum(analisi.condivisa_per_fascia)
    tetto_imprese = _tetto_premi_imprese(incentivo, immessa_kwh, condivisa_kwh)
    spazio = TETTO_IMPRESE_SICUREZZA * tetto_imprese - numero(da_inizio_anno.get("pagato_imprese"))
    if sull_anno:
        # finale: il tetto si verifica a fine anno, non a ogni turno. Incentivo proiettato a fine anno con
        # l'entrata di questo turno, spazio rimasto diviso sui turni che restano (al più 1,5 volte la media)
        turni_rimasti = max(1, analisi.turni_rimasti)
        incentivo_anno = numero(da_inizio_anno.get("incentivo_maturato")) + entrata_attesa * turni_rimasti
        tetto_anno = _tetto_premi_imprese(incentivo_anno, immessa_kwh, condivisa_kwh)
        spazio_anno = TETTO_IMPRESE_SICUREZZA * tetto_anno - numero(da_inizio_anno.get("pagato_imprese"))
        if spazio_anno > 0:
            spazio = max(spazio, min(spazio_anno, SPAZIO_IMPRESE_SU_MEDIA_MAX * spazio_anno / turni_rimasti))
        else:
            spazio = min(spazio, 0.0)
    costo_imprese = costo_listino(listino, membri, "impresa")
    if costo_imprese > max(spazio, 0.0):
        fattore = max(spazio, 0.0) / costo_imprese
        _scala(listino, "impresa", fattore)
        info["tetto_imprese"] = round(fattore, 3)
    info["spazio_imprese"] = round(spazio, 2)


def applica_tetti(listino, analisi: Analisi, obs, membri, par, perm_costo, info, ctx: dict | None = None,
                  disponibile_eur: float | None = None, quota_max: float | None = None,
                  imprese_sull_anno: bool = False) -> None:
    """Tetto di spesa per turno e tetto premi imprese (regola del 55%); modifica il listino sul posto.
    disponibile_eur: quanto si può spendere oltre l'entrata (default: disponibile della manche 1); quota_max:
    tetto alla quota dell'incentivo atteso girata ai membri (default: nessuno oltre 0,6 + 0,25 × aggressività);
    imprese_sull_anno: lo spazio delle imprese si conta sull'incentivo proiettato a fine anno (manche finale)."""
    entrata_attesa = analisi.entrata_attesa()
    _applica_tetto_di_spesa(listino, obs, membri, par, perm_costo, info, entrata_attesa, disponibile_eur, quota_max, ctx)
    _applica_tetto_imprese(listino, analisi, obs, membri, info, entrata_attesa, imprese_sull_anno)
