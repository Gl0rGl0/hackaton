"""Pareggio mirato del listino (piano-manche-finale.md, sezione 6, correzione 2, prima versione senza solver).

Per i segmenti che rendono si confronta il valore del nostro listino con quello del miglior concorrente sullo
stesso profilo (kWh per fascia del membro o del candidato): uscite 3 su 3.159 quando valevamo almeno quanto il
miglior concorrente, 136 su 2.747 quando valevamo meno. Si alza solo il canale che conta per il segmento:
- consumatori di giorno (PMI consumatrici, industrie; famiglie consumatrici quando il prelievo diurno è già
  condiviso): prelievo nelle fasce 8-20;
- produttori quando la loro immissione di giorno è condivisa (inverno): immissione nelle fasce 8-16.
Il livello è il più basso che porta almeno QUOTA_OBIETTIVO del peso del segmento a θ volte il miglior concorrente
(θ = THETA_TENERE per i nostri membri, THETA_PRENDERE per i bersagli delle offerte), mai sopra il tetto di fascia
(tariffa × quota condivisa in avanti) né oltre la spesa ammessa. Ogni errore lascia il listino com'era.
Nessun testo libero viene letto qui.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Callable

from cer.comuni import FASCE, come_dict, data, limite, numero
from cer.mercato import (GIORNI_MESE, LISTINO_MAX_DEFAULT, candidati_puliti, cer_di_origine, costo_listino,
                         energia_candidato, listini_concorrenti, profili_tipo, solare_per_stimare_candidati,
                         valore_listino)
from cer.osservazione.analisi import FASCE_DI_GIORNO, Analisi

log = logging.getLogger("pareggio")

THETA_TENERE = 1.05      # un nostro membro è "alla pari" se da noi prende almeno il 5% più che dal miglior rivale
THETA_PRENDERE = 1.2     # un candidato di un'altra CER lo è se da noi prenderebbe almeno il 20% in più
THETA_LIBERO = 1.0       # a un candidato senza CER basta quanto offre il miglior rivale
QUOTA_OBIETTIVO = 0.8    # quota del peso del segmento da portare alla pari
PASSI = 18               # dimezzamenti nella ricerca del livello
PESO_MINIMO_KWH = 0.5    # chi muove meno di questi kWh nel turno non entra nel conto
TOLLERANZA_CONFRONTO_EUR = 1e-9
TOLLERANZA_TETTO_EUR_KWH = 1e-6


@dataclass(frozen=True)
class Segmento:
    """Un gruppo di membri e candidati che rende, e la parte del listino che si alza per tenerlo o prenderlo."""
    nome: str
    categoria: str
    canale: str                  # "immissione" o "prelievo": l'unico canale che si alza
    fasce: tuple[int, ...]       # le fasce che si alzano
    tipi: tuple[str, ...]
    marginale_minimo: float      # il segmento si attiva se la quota condivisa media di 8-16 arriva qui


SEGMENTI = (
    Segmento("consumatori_imprese", "impresa", "prelievo", (2, 3, 4), ("pmi_consumatrice", "piccola_industria"), 0.3),
    Segmento("produttori_imprese", "impresa", "immissione", (2, 3),
             ("produttore_immissione_totale", "pmi_prosumer", "piccola_industria"), 0.6),
    # famiglie consumatrici solo quando il prelievo di giorno è già condiviso da solo (primavera ed estate)
    Segmento("consumatori_famiglie", "non_impresa", "prelievo", (2, 3, 4), ("famiglia_consumatrice",), 0.45),
    Segmento("produttori_famiglie", "non_impresa", "immissione", (2, 3), ("famiglia_prosumer",), 0.6),
)


@dataclass(frozen=True)
class Obiettivi:
    """Quanto il pareggio deve valere rispetto ai rivali (i default sono quelli della finale)."""
    theta_tenere: float = THETA_TENERE
    theta_prendere: float = THETA_PRENDERE
    theta_libero: float = THETA_LIBERO
    quota_obiettivo: float = QUOTA_OBIETTIVO
    sempre_attivi: tuple[str, ...] = ()     # segmenti attivi anche sotto il loro marginale minimo
    tetto_minimo: float = 0.0               # tetto di fascia mai sotto questa quota della tariffa (per tenere chi
    #                                         vale poco adesso ma molto più avanti, come i produttori d'estate)
    con_candidati: bool = True              # False: si guardano solo i nostri membri (tenere, non prendere)
    segmenti: tuple = ()                    # segmenti da usare, in ordine di priorità (vuoto: SEGMENTI)


OBIETTIVI_FINALE = Obiettivi()


@dataclass
class _Cliente:
    """Un nostro membro (da tenere) o un candidato contattabile (da prendere) di un segmento."""
    immissione: list[float]          # kWh per fascia nel turno
    prelievo: list[float]
    vantaggio_richiesto: float       # θ: quante volte il miglior rivale dobbiamo valere perché sia "alla pari"
    peso: float                      # kWh mossi nel turno: quanto conta nel segmento
    valore_miglior_rivale: float     # € che prenderebbe nel turno dal rivale che lo paga di più


def _marginale(analisi: Analisi, canale: str) -> list[float]:
    return analisi.marginale_immissione if canale == "immissione" else analisi.marginale_prelievo


def _attivo(segmento: Segmento, analisi: Analisi) -> bool:
    """Il segmento rende solo dove l'energia in più sarebbe condivisa (fasce 8-16)."""
    marginale = _marginale(analisi, segmento.canale)
    marginale_di_giorno = sum(marginale[fascia] for fascia in FASCE_DI_GIORNO) / len(FASCE_DI_GIORNO)
    return marginale_di_giorno >= segmento.marginale_minimo


def _valore_miglior_rivale(concorrenti, categoria: str, immissione, prelievo, mesi: float, solo_cer=None) -> float:
    """€ che il profilo prenderebbe nel turno (premi più permanenza) dal concorrente che lo paga di più; con
    `solo_cer` si guarda soltanto quella CER (quella in cui il candidato sta adesso)."""
    return max((valore_listino(listino_rivale, categoria, immissione, prelievo) + permanenza_rivale[categoria] * mesi
                for id_rivale, listino_rivale, permanenza_rivale in concorrenti
                if solo_cer is None or id_rivale == solo_cer), default=0.0)


def _clienti_del_segmento(segmento: Segmento, analisi: Analisi, obs: dict, membri: list, concorrenti,
                          nostro_id, mesi: float, obiettivi: Obiettivi = OBIETTIVI_FINALE) -> list[_Cliente]:
    """I nostri membri del segmento (si confrontano con tutti i concorrenti) e i candidati contattabili (chi sta
    in un'altra CER si confronta con quella, chi è libero con tutti)."""
    categoria = segmento.categoria
    clienti = []
    for membro in membri:
        if membro["tipo"] in segmento.tipi and membro["categoria"] == categoria:
            peso = sum(membro["prelievo"]) + sum(membro["immissione"])
            if peso > PESO_MINIMO_KWH:
                rivale = _valore_miglior_rivale(concorrenti, categoria, membro["immissione"], membro["prelievo"], mesi)
                clienti.append(_Cliente(membro["immissione"], membro["prelievo"], obiettivi.theta_tenere, peso, rivale))
    if not obiettivi.con_candidati:
        return clienti
    solare = solare_per_stimare_candidati(obs, analisi)
    forme_consumo = profili_tipo(analisi, membri)
    gia_membri = {membro["id"] for membro in membri}
    inizio = data(obs.get("tick_start"))
    for candidato in candidati_puliti(obs):
        if candidato["id"] in gia_membri or candidato["tipo"] not in segmento.tipi:
            continue
        if candidato["categoria"] != categoria:
            continue
        libero = data(candidato.get("libero_dal"))
        if libero and inizio and libero > inizio:
            continue
        immissione, prelievo = energia_candidato(candidato, analisi, solare, forme_consumo)
        peso = sum(immissione) + sum(prelievo)
        if peso <= PESO_MINIMO_KWH:
            continue
        origine = cer_di_origine(candidato, nostro_id)
        rivale = _valore_miglior_rivale(concorrenti, categoria, immissione, prelievo, mesi, solo_cer=origine)
        clienti.append(_Cliente(immissione, prelievo, obiettivi.theta_prendere if origine else obiettivi.theta_libero,
                                peso, rivale))
    return clienti


def _quota_alla_pari(listino: dict, categoria: str, clienti: list[_Cliente], permanenza_nostra: float,
                     mesi: float) -> float:
    """Quota (sul peso in kWh) dei clienti del segmento per cui valiamo almeno θ volte il miglior rivale."""
    peso_totale = peso_alla_pari = 0.0
    for cliente in clienti:
        valore_nostro = (valore_listino(listino, categoria, cliente.immissione, cliente.prelievo)
                         + permanenza_nostra * mesi)
        peso_totale += cliente.peso
        if valore_nostro >= cliente.vantaggio_richiesto * cliente.valore_miglior_rivale - TOLLERANZA_CONFRONTO_EUR:
            peso_alla_pari += cliente.peso
    return peso_alla_pari / peso_totale if peso_totale > 0 else 1.0


def _con_livello(listino: dict, segmento: Segmento, livello: float, tetti_fascia: list[float]) -> dict:
    """Copia del listino con le fasce del segmento portate almeno a `livello` (mai sopra il tetto di fascia)."""
    nuovo = {categoria: {canale: list(prezzi) for canale, prezzi in listino[categoria].items()}
             for categoria in listino}
    prezzi_canale = nuovo[segmento.categoria][segmento.canale]
    for fascia in segmento.fasce:
        prezzi_canale[fascia] = round(max(prezzi_canale[fascia], min(tetti_fascia[fascia], livello)), 4)
    return nuovo


def _livello_piu_basso(accettabile: Callable[[float], bool], massimo: float) -> float | None:
    """Per dimezzamenti, il livello più basso fra 0 e `massimo` che `accettabile` approva; None se nessuno dei
    livelli provati va bene."""
    basso, alto, scelto = 0.0, massimo, None
    for _ in range(PASSI):
        medio = (basso + alto) / 2
        if accettabile(medio):
            scelto, alto = medio, medio
        else:
            basso = medio
    return scelto


def _livello_piu_alto(accettabile: Callable[[float], bool], massimo: float) -> float:
    """Per dimezzamenti, il livello più alto fra 0 e `massimo` che `accettabile` approva; 0 se nessuno."""
    basso, alto, scelto = 0.0, massimo, 0.0
    for _ in range(PASSI):
        medio = (basso + alto) / 2
        if accettabile(medio):
            scelto, basso = medio, medio
        else:
            alto = medio
    return scelto


def _pareggia_segmento(listino: dict, segmento: Segmento, analisi: Analisi, membri: list,
                       clienti: list[_Cliente], permanenza_nostra: float, mesi: float, listino_max: float,
                       spesa_max: float, spesa_imprese_max: float | None = None,
                       quota_obiettivo: float = QUOTA_OBIETTIVO, tetto_minimo: float = 0.0) -> dict:
    """Alza sul posto il canale del segmento al livello scelto e ritorna l'esito per il diario: la quota alla
    pari "prima", e se si è mosso qualcosa il "livello" e la quota "dopo"; "tetto" se non c'era spazio per alzare."""
    categoria, canale = segmento.categoria, segmento.canale
    marginale = _marginale(analisi, canale)
    tetti_fascia = [min(listino_max, analisi.tariffa * max(marginale[fascia], tetto_minimo)) for fascia in range(FASCE)]
    quota_prima = _quota_alla_pari(listino, categoria, clienti, permanenza_nostra, mesi)
    if quota_prima >= quota_obiettivo:
        return {"prima": round(quota_prima, 2)}
    livello_massimo = max(tetti_fascia[fascia] for fascia in segmento.fasce)
    prezzo_piu_alto_ora = max(listino[categoria][canale][fascia] for fascia in segmento.fasce)
    if livello_massimo <= prezzo_piu_alto_ora + TOLLERANZA_TETTO_EUR_KWH:
        return {"prima": round(quota_prima, 2), "tetto": True}

    def entro_la_spesa(livello: float) -> bool:
        prova = _con_livello(listino, segmento, livello, tetti_fascia)
        if costo_listino(prova, membri) > spesa_max:
            return False
        return (spesa_imprese_max is None or categoria != "impresa"
                or costo_listino(prova, membri, "impresa") <= spesa_imprese_max)

    def raggiunge_obiettivo_entro_la_spesa(livello: float) -> bool:
        prova = _con_livello(listino, segmento, livello, tetti_fascia)
        if costo_listino(prova, membri) > spesa_max:
            return False
        if (spesa_imprese_max is not None and categoria == "impresa"
                and costo_listino(prova, membri, "impresa") > spesa_imprese_max):
            return False
        return _quota_alla_pari(prova, categoria, clienti, permanenza_nostra, mesi) >= quota_obiettivo

    # il livello più basso che raggiunge l'obiettivo, entro la spesa
    livello = _livello_piu_basso(raggiunge_obiettivo_entro_la_spesa, livello_massimo)
    if livello is None:  # obiettivo fuori portata: il più alto che la spesa regge
        livello = _livello_piu_alto(entro_la_spesa, livello_massimo)
    nuovo = _con_livello(listino, segmento, livello, tetti_fascia)
    for categoria_listino in listino:
        listino[categoria_listino] = nuovo[categoria_listino]
    quota_dopo = _quota_alla_pari(listino, categoria, clienti, permanenza_nostra, mesi)
    return {"prima": round(quota_prima, 2), "livello": round(livello, 4), "dopo": round(quota_dopo, 2)}


def pareggia(listino: dict, analisi: Analisi, obs: dict, membri: list, perm: dict, spesa_max: float,
             info: dict, spesa_imprese_max: float | None = None, obiettivi: Obiettivi = OBIETTIVI_FINALE) -> None:
    """Modifica il listino sul posto e scrive l'esito in info["pareggio"].
    perm: la nostra permanenza {categoria: €/mese}; spesa_max: costo del listino ammesso per il turno (sui
    membri attuali); spesa_imprese_max: tetto opzionale per la categoria impresa (regola del 55%)."""
    try:
        listino_max = numero(limite(obs, "listino_max_eur_kwh", LISTINO_MAX_DEFAULT))
        nostro_id = come_dict(obs.get("cer")).get("id")
        concorrenti = listini_concorrenti(obs, nostro_id)
        if not concorrenti:
            return
        mesi = analisi.giorni / GIORNI_MESE
        esito = {}
        for segmento in (obiettivi.segmenti or SEGMENTI):
            if not _attivo(segmento, analisi) and segmento.nome not in obiettivi.sempre_attivi:
                continue
            clienti = _clienti_del_segmento(segmento, analisi, obs, membri, concorrenti, nostro_id, mesi, obiettivi)
            if not clienti:
                continue
            esito[segmento.nome] = _pareggia_segmento(listino, segmento, analisi, membri, clienti,
                                                      perm.get(segmento.categoria, 0.0), mesi, listino_max, spesa_max,
                                                      spesa_imprese_max, obiettivi.quota_obiettivo,
                                                      obiettivi.tetto_minimo)
        if esito:
            info["pareggio"] = esito
    except Exception:  # noqa: BLE001
        log.exception("pareggio fallito: listino invariato")
