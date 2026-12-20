"""Pulizia delle serie dei membri e conti per fascia. Solo numeri: nessun testo libero viene letto qui.

Le serie `last_tick_kwh` sono sporche (misurato sulla prova del 19/12): -9999, 'NaN', 'n/d', virgole
decimali ('5,51'), ore duplicate, valori in Wh invece di kWh (x1000), flag di qualità non affidabili.

Il risultato è un'`Analisi`: per ogni membro un `Profilo` pulito e, per la comunità, i kWh immessi, prelevati e
condivisi in ognuna delle sei fasce di quattro ore, più il *valore marginale* di ogni fascia, cioè la frazione
di un kWh in più (immesso o prelevato) che verrebbe condivisa. Su questi numeri si costruiscono listino e offerte.
"""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass, field

from cer.comuni import FASCE, come_dict, come_lista, numero

ORE_GIORNO = 24
ORE_FASCIA = ORE_GIORNO // FASCE
FASCE_DI_GIORNO = (2, 3)  # le fasce 8-12 e 12-16, quelle del sole
TARIFFA_DEFAULT = 0.20  # €/kWh condiviso, misurata sulla prova
TARIFFA_MIN, TARIFFA_MAX = 0.08, 0.30
CONDIVISA_MINIMA_PER_TARIFFA_KWH = 200   # sotto questa energia condivisa il rapporto incentivo/kWh non è affidabile

# tetti di plausibilità per i dati dichiarati dai candidati (le dichiarazioni sono gonfiate o sbagliate)
KWP_MAX_TIPO = {
    "famiglia_consumatrice": 0.0, "pmi_consumatrice": 0.0,
    "famiglia_prosumer": 20.0, "pmi_prosumer": 200.0,
    "piccola_industria": 1000.0, "produttore_immissione_totale": 1000.0,
}
CONSUMO_MAX_TIPO = {
    "famiglia_consumatrice": 12_000.0, "famiglia_prosumer": 12_000.0,
    "pmi_consumatrice": 300_000.0, "pmi_prosumer": 300_000.0,
    "piccola_industria": 3_000_000.0, "produttore_immissione_totale": 50_000.0,
}
# prelievo orario massimo plausibile per tipo (kWh in un'ora)
PRE_ORARIO_MAX = {
    "famiglia_consumatrice": 8.0, "famiglia_prosumer": 8.0,
    "pmi_consumatrice": 150.0, "pmi_prosumer": 150.0,
    "piccola_industria": 2500.0, "produttore_immissione_totale": 10.0,
}
PRE_ORARIO_MAX_TIPO_IGNOTO = 2500.0
PRODUTTORI = ("famiglia_prosumer", "pmi_prosumer", "piccola_industria", "produttore_immissione_totale")

# ---- pulizia delle serie orarie ----
KWP_MAX_MEMBRO = 5000
BATTERIA_MAX_KWH = 5000
ORE_SERIE_MAX = ORE_GIORNO * 400
IMMISSIONE_PER_KWP_MAX = 1.1        # kWh immessi in un'ora per kWp installato, al massimo
IMMISSIONE_SENZA_IMPIANTO_KWH = 0.5  # senza impianto può immettere solo da batteria
IMMISSIONE_PER_KWH_BATTERIA = 0.6   # kWh immessi in un'ora per kWh di batteria, al massimo
WH_PER_KWH = 1000
PICCO_SU_MEDIANA_MAX = 15           # un valore oltre 15 volte la mediana della serie è fuori scala
SOGLIA_FUORI_SCALA_MIN_KWH = 1.0
COPERTURA_MINIMA = 0.3              # sotto il 30% delle ore lette il profilo non si usa
COPERTURA_AFFIDABILE = 0.7          # dal 70% in su il profilo è affidabile

# ---- conti della comunità ----
PESO_MINIMO_ORA = 0.01              # kWh aggiunti a ogni ora, così anche le ore quasi vuote contano nei marginali
KWP_MINIMI_PER_RESA = 5             # sotto questi kWp totali la resa dei nostri impianti non è una stima
RESA_PER_KWP_DI_RISERVA = [0.0, 0.0, 1.2, 1.4, 0.4, 0.0]  # kWh/kWp/giorno per fascia, valori prudenti
INDICE_SOLARE_MAX = 2               # un indice solare oltre 2 è un dato sbagliato
RAPPORTO_SOLARE_MIN, RAPPORTO_SOLARE_MAX = 0.5, 2.0
SPAZIO_IGNOTO_KWH = 1e6             # senza serie (primo turno) lo spazio per i produttori è ignoto: nessun limite
TURNI_PARTITA_DEFAULT = 15
GIORNI_TURNO_MIN, GIORNI_TURNO_MAX, GIORNI_TURNO_DEFAULT = 1, 60, 25


def valore(x) -> float | None:
    """Numero pulito o None: accetta '5,51', scarta NaN, 'n/d', negativi e sentinelle."""
    if isinstance(x, bool) or x is None:
        return None
    if isinstance(x, str):
        try:
            x = float(x.strip().replace(",", "."))
        except ValueError:
            return None
    if not isinstance(x, (int, float)):
        return None
    numero_letto = float(x)
    if not math.isfinite(numero_letto) or numero_letto < 0:
        return None
    return numero_letto


@dataclass
class Profilo:
    """kWh medi per ora, per fascia, di un membro nel turno precedente."""
    immissione: list[float]
    prelievo: list[float]
    serie_oraria: list[tuple[float, float]] = field(default_factory=list)  # ricostruita: (immissione, prelievo)
    affidabile: bool = True


# ------------------------------------------------------------------ profilo di un membro

def _pulisci_canale(letture: list[tuple[int, float]], tetto: float) -> dict[int, float]:
    """{ora: kWh} senza i valori fuori scala: prova a leggerli come Wh (/1000), altrimenti li scarta.
    letture: (ora, valore) di un canale (immissione o prelievo); tetto: kWh massimi plausibili in un'ora
    (0 = nessun tetto)."""
    if not letture:
        return {}
    positivi = sorted(kwh for _, kwh in letture if kwh > 0)
    mediana = positivi[len(positivi) // 2] if positivi else 0.0
    if tetto > 0 and mediana > tetto:  # serie intera in Wh
        letture = [(ora, kwh / WH_PER_KWH) for ora, kwh in letture]
        mediana /= WH_PER_KWH
    soglia = max(PICCO_SU_MEDIANA_MAX * mediana, SOGLIA_FUORI_SCALA_MIN_KWH)
    soglia = min(soglia, tetto) if tetto > 0 else soglia
    pulite: dict[int, float] = {}
    for ora, kwh in letture:
        if kwh > soglia:  # fuori scala: forse è in Wh, altrimenti si scarta
            kwh = kwh / WH_PER_KWH if kwh / WH_PER_KWH <= soglia else None
        if kwh is not None and ora not in pulite:
            pulite[ora] = kwh
    return pulite


def _ora_di_inizio(inizio) -> int:
    """Ora del giorno (0-23) da cui parte la serie, letta da 'AAAA-MM-GGTHH:...'; 0 se non si legge."""
    testo = str(inizio or "")
    return int(testo[11:13]) if len(testo) >= 13 and testo[11:13].isdigit() else 0


def _letture_valide(righe, ore_serie: int) -> tuple[list[tuple[int, float]], list[tuple[int, float]], set[int]]:
    """Letture leggibili della serie [ora, immissione, prelievo, ...]: (immissione, prelievo, ore viste).
    Si scartano le righe malformate, le ore fuori dalla serie e le ore ripetute (vale la prima)."""
    letture_immissione, letture_prelievo, ore_viste = [], [], set()
    for riga in come_lista(righe):
        if not isinstance(riga, list) or len(riga) < 3 or isinstance(riga[0], bool) or not isinstance(riga[0], int):
            continue
        ora = riga[0]
        if not 0 <= ora < ore_serie or ora in ore_viste:
            continue
        immissione, prelievo = valore(riga[1]), valore(riga[2])
        if immissione is None and prelievo is None:
            continue
        ore_viste.add(ora)
        if immissione is not None:
            letture_immissione.append((ora, immissione))
        if prelievo is not None:
            letture_prelievo.append((ora, prelievo))
    return letture_immissione, letture_prelievo, ore_viste


def _tetto_immissione_oraria(membro: dict, kwp: float) -> float:
    """kWh che il membro può immettere al massimo in un'ora: dall'impianto più dalla batteria."""
    tetto = kwp * IMMISSIONE_PER_KWP_MAX if kwp > 0 else IMMISSIONE_SENZA_IMPIANTO_KWH
    tetto += numero(membro.get("battery_kwh"), 0, BATTERIA_MAX_KWH) * IMMISSIONE_PER_KWH_BATTERIA
    return tetto


def _medie_per_ora_del_giorno(kwh_per_ora: dict[int, float], ora_di_inizio: int) -> list[float]:
    """Media per ognuna delle 24 ore del giorno, per riempire le ore mancanti; un'ora del giorno mai letta prende
    la media di tutta la serie."""
    letture_per_ora_del_giorno: list[list[float]] = [[] for _ in range(ORE_GIORNO)]
    for ora, kwh in kwh_per_ora.items():
        letture_per_ora_del_giorno[(ora_di_inizio + ora) % ORE_GIORNO].append(kwh)
    tutte = list(kwh_per_ora.values())
    media_generale = statistics.fmean(tutte) if tutte else 0.0
    return [statistics.fmean(letture) if letture else media_generale for letture in letture_per_ora_del_giorno]


def _medie_per_fascia(medie_orarie: list[float]) -> list[float]:
    """kWh medi per ora dentro ognuna delle sei fasce."""
    return [sum(medie_orarie[fascia * ORE_FASCIA:(fascia + 1) * ORE_FASCIA]) / ORE_FASCIA for fascia in range(FASCE)]


def profilo_membro(membro: dict) -> Profilo | None:
    """Profilo pulito del membro dalla serie oraria dell'ultimo turno; None se la serie manca o copre meno del
    30% delle ore. Le ore mancanti si riempiono con la media della stessa ora del giorno."""
    serie = come_dict(membro.get("last_tick_kwh"))
    ore_serie = int(numero(serie.get("ore"), 0, ORE_SERIE_MAX))
    if ore_serie <= 0:
        return None
    ora_di_inizio = _ora_di_inizio(serie.get("inizio"))
    kwp = numero(membro.get("kwp"), 0, KWP_MAX_MEMBRO)
    letture_immissione, letture_prelievo, ore_viste = _letture_valide(serie.get("serie"), ore_serie)
    immissione = _pulisci_canale(letture_immissione, _tetto_immissione_oraria(membro, kwp))
    prelievo_orario_max = PRE_ORARIO_MAX.get(str(membro.get("type")), PRE_ORARIO_MAX_TIPO_IGNOTO)
    prelievo = _pulisci_canale(letture_prelievo, prelievo_orario_max)
    if len(ore_viste) < COPERTURA_MINIMA * ore_serie:
        return None

    medie_immissione = _medie_per_ora_del_giorno(immissione, ora_di_inizio)
    medie_prelievo = _medie_per_ora_del_giorno(prelievo, ora_di_inizio)
    serie_oraria = []
    for ora in range(ore_serie):
        ora_del_giorno = (ora_di_inizio + ora) % ORE_GIORNO
        serie_oraria.append((immissione.get(ora, medie_immissione[ora_del_giorno]),
                             prelievo.get(ora, medie_prelievo[ora_del_giorno])))
    return Profilo(_medie_per_fascia(medie_immissione), _medie_per_fascia(medie_prelievo), serie_oraria,
                   len(ore_viste) >= COPERTURA_AFFIDABILE * ore_serie)


# ------------------------------------------------------------------ analisi della comunità

@dataclass
class Analisi:
    tick: int
    turni_rimasti: int
    giorni: float
    tariffa: float
    membri: list[dict]
    profili: dict[str, Profilo]
    # aggregati per fascia nel turno precedente, kWh totali
    immessa_per_fascia: list[float]
    prelevata_per_fascia: list[float]
    condivisa_per_fascia: list[float]
    # valore marginale: frazione condivisa di un kWh in più immesso / prelevato, per fascia
    marginale_immissione: list[float]
    marginale_prelievo: list[float]
    rapporto_solare: float
    ore_osservate: int
    kwh_per_kwp_giorno: list[float]  # immissione per kWp per giorno, per fascia, dei nostri produttori
    # spazio libero per fascia nel prossimo turno: kWh che un nuovo produttore potrebbe ancora condividere
    # (prelievo oggi scoperto) e kWh che un nuovo consumatore potrebbe ancora condividere (immissione in eccesso)
    spazio_immissione: list[float]
    spazio_prelievo: list[float]

    def entrata_attesa(self) -> float:
        """€ di incentivo attesi nel prossimo turno: l'energia condivisa nelle ore osservate, riportata ai giorni
        del turno, per la tariffa."""
        return self.tariffa * sum(self.condivisa_per_fascia) * (self.giorni * 24 / max(self.ore_osservate, 1))


def tariffa_stimata(obs: dict) -> float:
    """€ di incentivo per kWh condiviso: dall'ultimo estratto mensile se c'è abbastanza energia (il mese più
    recente pesa di più: la tariffa segue il prezzo), altrimenti da inizio anno, altrimenti il valore di default."""
    cer = come_dict(obs.get("cer"))
    da_inizio_anno = come_dict(cer.get("year_to_date"))
    incentivo_anno = numero(da_inizio_anno.get("incentivo_maturato"))
    condivisa_anno = numero(da_inizio_anno.get("energia_condivisa_kwh"))
    estratti = [estratto for estratto in come_lista(cer.get("estratti_mensili")) if isinstance(estratto, dict)]
    if estratti:
        totali_mese = come_dict(estratti[-1].get("cer_totali"))
        incentivo_mese = numero(totali_mese.get("incentivo_maturato_eur"))
        condivisa_mese = numero(totali_mese.get("condivisa_kwh"))
        if condivisa_mese > CONDIVISA_MINIMA_PER_TARIFFA_KWH:
            return numero(incentivo_mese / condivisa_mese, TARIFFA_MIN, TARIFFA_MAX)
    if condivisa_anno > CONDIVISA_MINIMA_PER_TARIFFA_KWH:
        return numero(incentivo_anno / condivisa_anno, TARIFFA_MIN, TARIFFA_MAX)
    return TARIFFA_DEFAULT


def somma_solare(obs: dict) -> float:
    """Somma dell'indice solare previsto su tutte le ore del turno (i valori non plausibili si saltano)."""
    totale = 0.0
    for giorno in come_lista(come_dict(obs.get("forecast")).get("indice_solare")):
        for indice_grezzo in come_lista(giorno):
            indice = valore(indice_grezzo)
            if indice is not None and indice <= INDICE_SOLARE_MAX:
                totale += indice
    return totale


def _somma_oraria(profili: dict[str, Profilo]) -> tuple[list[float], list[float]]:
    """kWh immessi e prelevati da tutta la comunità, ora per ora del turno osservato."""
    ore_osservate = max((len(profilo.serie_oraria) for profilo in profili.values()), default=0)
    immessa_per_ora, prelevata_per_ora = [0.0] * ore_osservate, [0.0] * ore_osservate
    for profilo in profili.values():
        for ora, (immissione, prelievo) in enumerate(profilo.serie_oraria[:ore_osservate]):
            immessa_per_ora[ora] += immissione
            prelevata_per_ora[ora] += prelievo
    return immessa_per_ora, prelevata_per_ora


@dataclass
class _ContiPerFascia:
    """Conti della comunità nel turno osservato, una voce per fascia."""
    immessa: list[float]
    prelevata: list[float]
    condivisa: list[float]
    marginale_immissione: list[float]
    marginale_prelievo: list[float]
    prelievo_scoperto: list[float]       # kWh prelevati oltre l'immissione: spazio per un nuovo produttore
    immissione_in_eccesso: list[float]   # kWh immessi oltre il prelievo: spazio per un nuovo consumatore


def _conti_per_fascia(immessa_per_ora: list[float], prelevata_per_ora: list[float]) -> _ContiPerFascia:
    """Per ogni fascia: kWh immessi, prelevati e condivisi (ora per ora il minimo dei due), spazio libero e
    valore marginale. Il marginale dell'immissione è la quota delle ore, pesate con l'immissione, in cui il
    prelievo supera l'immissione: lì un kWh immesso in più sarebbe condiviso. Per il prelievo vale il contrario."""
    immessa, prelevata, condivisa = [0.0] * FASCE, [0.0] * FASCE, [0.0] * FASCE
    immissione_condivisibile, prelievo_condivisibile = [0.0] * FASCE, [0.0] * FASCE
    peso_immissione, peso_prelievo = [0.0] * FASCE, [0.0] * FASCE
    prelievo_scoperto, immissione_in_eccesso = [0.0] * FASCE, [0.0] * FASCE
    for ora in range(len(immessa_per_ora)):
        fascia = (ora % ORE_GIORNO) // ORE_FASCIA
        immissione, prelievo = immessa_per_ora[ora], prelevata_per_ora[ora]
        immessa[fascia] += immissione
        prelevata[fascia] += prelievo
        condivisa[fascia] += min(immissione, prelievo)
        prelievo_scoperto[fascia] += max(0.0, prelievo - immissione)
        immissione_in_eccesso[fascia] += max(0.0, immissione - prelievo)
        # pesi: il profilo attuale più un minimo, così anche le ore quasi vuote contano
        peso_immissione[fascia] += immissione + PESO_MINIMO_ORA
        peso_prelievo[fascia] += prelievo + PESO_MINIMO_ORA
        if immissione < prelievo:   # un kWh immesso in più qui sarebbe condiviso
            immissione_condivisibile[fascia] += immissione + PESO_MINIMO_ORA
        if immissione > prelievo:   # un kWh prelevato in più qui sarebbe condiviso
            prelievo_condivisibile[fascia] += prelievo + PESO_MINIMO_ORA
    marginale_immissione = [immissione_condivisibile[fascia] / peso_immissione[fascia]
                            if peso_immissione[fascia] > 0 else 1.0 for fascia in range(FASCE)]
    marginale_prelievo = [prelievo_condivisibile[fascia] / peso_prelievo[fascia]
                          if peso_prelievo[fascia] > 0 else 0.0 for fascia in range(FASCE)]
    return _ContiPerFascia(immessa, prelevata, condivisa, marginale_immissione, marginale_prelievo,
                           prelievo_scoperto, immissione_in_eccesso)


def _kwh_per_kwp_giorno(membri: list[dict], profili: dict[str, Profilo]) -> list[float]:
    """Produzione immessa per kWp per giorno dei nostri impianti, per fascia: serve a stimare i candidati."""
    kwp_totali = sum(numero(membro.get("kwp"), 0, KWP_MAX_TIPO.get(str(membro.get("type")), 1000))
                     for membro in membri if membro["id"] in profili)
    if kwp_totali <= KWP_MINIMI_PER_RESA:
        return list(RESA_PER_KWP_DI_RISERVA)
    return [sum(profilo.immissione[fascia] for profilo in profili.values()) * ORE_FASCIA / kwp_totali
            for fascia in range(FASCE)]


def _rapporto_solare(solare: float, solare_precedente: float | None) -> float:
    """Sole previsto nel prossimo turno diviso quello del turno osservato (1 se manca uno dei due)."""
    if solare_precedente and solare_precedente > 1 and solare > 0:
        return numero(solare / solare_precedente, RAPPORTO_SOLARE_MIN, RAPPORTO_SOLARE_MAX)
    return 1.0


def analizza(obs: dict, solare_precedente: float | None = None, ctx: dict | None = None) -> Analisi:
    """Analisi del turno: profili puliti dei membri e conti per fascia della comunità.
    solare_precedente: somma dell'indice solare del turno prima (quello a cui si riferiscono le serie)."""
    cer = come_dict(obs.get("cer"))
    membri = [membro for membro in come_lista(cer.get("members"))
              if isinstance(membro, dict) and isinstance(membro.get("id"), str)]
    profili = {}
    for membro in membri:
        profilo = profilo_membro(membro)
        if profilo is not None:
            profili[membro["id"]] = profilo

    immessa_per_ora, prelevata_per_ora = _somma_oraria(profili)
    ore_osservate = len(immessa_per_ora)
    conti = _conti_per_fascia(immessa_per_ora, prelevata_per_ora)
    rapporto_solare = _rapporto_solare(somma_solare(obs), solare_precedente)

    tick = int(numero(obs.get("tick")))
    turni_partita = int(numero(obs.get("n_ticks"), 1, 1000, TURNI_PARTITA_DEFAULT))
    giorni_turno = numero(come_dict(obs.get("forecast")).get("giorni"),
                          GIORNI_TURNO_MIN, GIORNI_TURNO_MAX, GIORNI_TURNO_DEFAULT)
    if ore_osservate:
        # dallo spazio misurato nelle ore osservate allo spazio atteso nel prossimo turno (quello dei consumatori
        # segue il sole: è immissione in eccesso)
        spazio_immissione = [kwh * giorni_turno * 24 / ore_osservate for kwh in conti.prelievo_scoperto]
        spazio_prelievo = [kwh * giorni_turno * 24 / ore_osservate * rapporto_solare
                           for kwh in conti.immissione_in_eccesso]
    else:
        spazio_immissione = [SPAZIO_IGNOTO_KWH] * FASCE
        spazio_prelievo = [0.0] * FASCE
    return Analisi(
        tick=tick, turni_rimasti=max(turni_partita - tick, 1), giorni=giorni_turno,
        tariffa=tariffa_stimata(obs), membri=membri, profili=profili,
        immessa_per_fascia=conti.immessa, prelevata_per_fascia=conti.prelevata, condivisa_per_fascia=conti.condivisa,
        marginale_immissione=conti.marginale_immissione, marginale_prelievo=conti.marginale_prelievo,
        rapporto_solare=rapporto_solare, ore_osservate=ore_osservate,
        kwh_per_kwp_giorno=_kwh_per_kwp_giorno(membri, profili),
        spazio_immissione=spazio_immissione, spazio_prelievo=spazio_prelievo,
    )


def kwh_turno(profilo: Profilo, giorni: float, solare: float = 1.0) -> tuple[list[float], list[float]]:
    """kWh attesi nel prossimo turno per fascia (immissione scalata col sole previsto)."""
    ore_per_fascia_nel_turno = ORE_FASCIA * giorni
    return ([kwh * ore_per_fascia_nel_turno * solare for kwh in profilo.immissione],
            [kwh * ore_per_fascia_nel_turno for kwh in profilo.prelievo])
