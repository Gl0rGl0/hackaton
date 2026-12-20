"""Conto di cassa a ciclo chiuso sulle partite registrate (pacchetto F del piano manche 2).

(a) `ricostruisci(cartella)`: rifà la cassa registrata al centesimo con
        cassa[t+1] = cassa[t] + Σ movimenti[t+1] (tranne "sociale" e "capitale") − sociale deciso[t]
    ("sociale" nei movimenti del turno dopo è il versamento deciso al turno prima, "capitale" è già nella cassa
    del turno 0).

(b) `simula(partita, decisioni, cfg, scenario)`: ricalcola premi, sociale, rate dei bonus, permanenza, interessi e
    cassa per turno con decisioni diverse, tenendo fissi ingressi, uscite e incentivo veri. Le voci che non
    dipendono dalle decisioni (acconto, gestione, quote d'ingresso) restano quelle registrate; quelle che
    dipendono si correggono per differenza rispetto al giocato, così con le decisioni giocate la cassa simulata
    coincide con quella vera. `ciclo_chiuso(...)` chiude il giro: a ogni turno l'osservazione riceve la cassa
    simulata (e listino, permanenza, sociale dell'anno coerenti con le decisioni nuove) prima della strategia.

Modello dei premi (misurato sulla manche 1): premio del mese = Σ membri Σ fasce listino[categoria][canale][fascia] ×
kWh del canale (immissione e prelievo interi, non solo la parte condivisa), col listino in vigore in ogni ora.
kWh orari dalle serie `last_tick_kwh` (turno p dall'osservazione p+1), ripulite (virgole, duplicati, Wh, ore
mancanti riempite col profilo orario del membro) e tarate mese per mese sui totali ufficiali della CER
(`estratti_mensili[].cer_totali.immessa_kwh / prelevata_kwh`). Manche 1: errore mensile entro ±2,2%.

Approssimazioni:
- I kWh dei membri non cambiano col listino (spostamenti dei consumi non modellati), quindi nemmeno condivisa e
  incentivo: acconto e conguaglio restano quelli veri. Le uscite che un listino diverso provocherebbe non ci sono.
- Ingressi e uscite restano quelli veri. Chi è entrato prende il bonus della decisione nuova se questa gli fa
  un'offerta, altrimenti quello vero (prudente). Offerte nuove a chi non è entrato: costo zero, salvo lo scenario
  "tutte le offerte accettate" (bonus, quota, gestione, permanenza e premio medio del tipo; incentivo in più: zero).
- Bonus in tre rate ai saldi del mese d'ingresso e dei due successivi; le rate continuano dopo un'uscita.
- Permanenza: membri per categoria dell'osservazione col saldo × tariffa (entra solo come differenza di tariffa).
- Interessi: `INTERESSE_MESE` sul debito dopo il saldo, solo per la differenza fra debito simulato e vero.
- Saldi dopo l'ultima decisione (dicembre, o i mesi di una partita interrotta): stimati. Incentivo dal cumulato
  `year_to_date.incentivo_maturato`, esteso alle ore non osservate col ritmo dell'ultimo turno; premi col modello
  più le ore non osservate al ritmo dell'ultimo periodo e al listino dell'ultima decisione; gestione e
  permanenza sui membri finali; rate dei bonus ancora dovute. Niente quote e bonus di chi entra dopo l'ultima
  osservazione. Il conguaglio (20% dell'incentivo) arriva dopo: riportato a parte.

Nessun numero di scenario: date, turni, fido e limiti dalle registrazioni e da config.

Convenzioni dei nomi in questo modulo:
- `tick` è il numero di un turno. Il periodo `tick` è il tempo fra l'osservazione `tick` e la successiva: lo
  governa la decisione presa al turno `tick` e i suoi kWh si leggono dall'osservazione `tick + 1`.
- `mese` è sempre un indice da 0 (gennaio = 0), come `month` negli estratti mensili; solo `saldi_stimati`
  riporta il mese di calendario (da 1).
- `registrata` è una `Partita`: tutto quello che si è letto dai file di una partita registrata.
- I premi e gli altri importi per mese sono dizionari `mese -> euro`; la cassa è in centesimi, come nelle
  osservazioni, finché non esce nei risultati (`cassa_eur`).
"""
from __future__ import annotations

import json
import math
import statistics
import time
from array import array
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import NamedTuple

from cer import config
from cer.comuni import CATEGORIE, FASCE, come_dict, come_lista
from cer.percorsi import REGISTRAZIONI

ORE_GIORNO = 24
ORE_FASCIA = ORE_GIORNO // FASCE
# Movimenti che la ricostruzione (a) non somma: "sociale" è il versamento deciso al turno prima (si toglie il
# deciso), "capitale" è già nella cassa del turno 0.
VOCI_FUORI_RICOSTRUZIONE = ("sociale", "capitale")
# Movimenti che la simulazione (b) non somma: come sopra, più l'interesse, che si ricalcola sul debito simulato.
VOCI_FUORI_SALDO = ("sociale", "capitale", "interesse")

ORE_SERIE_MAX = ORE_GIORNO * 400    # una serie `last_tick_kwh` che dichiara più ore di così si scarta
FUORI_SCALA_VOLTE_MEDIANA = 20      # un valore orario oltre 20 volte la mediana del canale è fuori scala
SOGLIA_FUORI_SCALA_MIN_KWH = 1.0    # ma sotto 1 kWh in un'ora non lo è mai
WH_PER_KWH = 1000                   # un valore fuori scala si rilegge come Wh
TARATURA_MIN, TARATURA_MAX = 0.5, 2.0   # limiti del fattore di taratura sui totali ufficiali della CER
RATE_BONUS = 3                      # il bonus d'ingresso si paga in tre rate mensili uguali
ANNO_IGNOTO = 2000                  # anno di ripiego quando la partita non ha date leggibili
PARTITE_IN_MEMORIA = 6              # partite già lette che `carica` tiene da parte
TOLLERANZA_CASSA_EUR = 1e-9         # margine sotto una soglia di cassa prima di segnalarla superata
TOLLERANZA_DECISIONI = 1e-6         # due numeri di una decisione entro questo scarto sono lo stesso numero


# ---------------------------------------------------------------- lettura difensiva dei valori

def _numero_finito(valore, ripiego: float = 0.0) -> float:
    """`valore` come numero finito; `ripiego` per None, bool, testo non numerico, NaN e infiniti."""
    if isinstance(valore, bool) or valore is None:
        return ripiego
    try:
        numero = float(valore)
    except (TypeError, ValueError):
        return ripiego
    return numero if math.isfinite(numero) else ripiego


def _kwh_letti(valore) -> float | None:
    """kWh di una cella di una serie oraria: numero finito non negativo (anche testo con la virgola), altrimenti
    None."""
    if isinstance(valore, bool) or valore is None:
        return None
    if isinstance(valore, str):
        try:
            valore = float(valore.strip().replace(",", "."))
        except ValueError:
            return None
    if not isinstance(valore, (int, float)):
        return None
    kwh = float(valore)
    return kwh if math.isfinite(kwh) and kwh >= 0 else None


def _istante(testo) -> datetime | None:
    """Data e ora al minuto dai primi 16 caratteri (AAAA-MM-GGTHH:MM), None se non leggibile."""
    try:
        return datetime.fromisoformat(str(testo)[:16])
    except (TypeError, ValueError):
        return None


def _categoria_valida(categoria) -> str:
    """La categoria se è una di `CATEGORIE`, altrimenti "non_impresa"."""
    return categoria if categoria in CATEGORIE else "non_impresa"


def _categoria_e_tipo_per_id(elementi: list) -> dict:
    """id -> (category, type) per i membri o i candidati di un'osservazione (solo i dict con un id testuale)."""
    return {elemento.get("id"): (elemento.get("category"), elemento.get("type")) for elemento in elementi
            if isinstance(elemento, dict) and isinstance(elemento.get("id"), str)}


def _somma_per_mese(totali: dict, addendi: dict) -> None:
    """Somma sul posto gli importi `mese -> valore` di `addendi` a quelli di `totali`."""
    for mese, valore in addendi.items():
        totali[mese] = totali.get(mese, 0.0) + valore


def _ore_fra(inizio: datetime | None, fine: datetime | None) -> Iterator[datetime]:
    """Gli istanti da `inizio` (compreso) a `fine` (escluso), un'ora alla volta; nessuno se manca un estremo."""
    if not inizio or not fine:
        return
    istante = inizio
    while istante < fine:
        yield istante
        istante += timedelta(hours=1)


# ---------------------------------------------------------------- serie orarie dei membri

class SerieOraria(NamedTuple):
    """kWh di un membro ora per ora, senza buchi, a partire da `inizio`."""
    inizio: datetime
    immissione: array
    prelievo: array


def _togli_fuori_scala(kwh_per_ora: dict) -> dict:
    """Valori fuori scala rispetto alla mediana del canale: letti come Wh (/1000) o scartati."""
    positivi = sorted(kwh for kwh in kwh_per_ora.values() if kwh > 0)
    if not positivi:
        return kwh_per_ora
    mediana = positivi[len(positivi) // 2]
    soglia = max(FUORI_SCALA_VOLTE_MEDIANA * mediana, SOGLIA_FUORI_SCALA_MIN_KWH)
    puliti = {}
    for ora, kwh in kwh_per_ora.items():
        if kwh > soglia:
            kwh = kwh / WH_PER_KWH if kwh / WH_PER_KWH <= soglia else None
        if kwh is not None:
            puliti[ora] = kwh
    return puliti


def _letture_per_ora(righe: list, ore: int) -> tuple[dict, dict]:
    """Le righe `[ora, immissione, prelievo, ...]` di una serie come due dizionari `ora -> kWh`. Si scartano le
    righe malformate e le ore fuori dalla serie; di un'ora ripetuta vale la prima lettura valida di ogni canale."""
    immissione, prelievo = {}, {}
    for riga in righe:
        if not isinstance(riga, list) or len(riga) < 3 or isinstance(riga[0], bool) or not isinstance(riga[0], int):
            continue
        ora = riga[0]
        if not 0 <= ora < ore:
            continue
        immessa_kwh, prelevata_kwh = _kwh_letti(riga[1]), _kwh_letti(riga[2])
        if immessa_kwh is not None and ora not in immissione:
            immissione[ora] = immessa_kwh
        if prelevata_kwh is not None and ora not in prelievo:
            prelievo[ora] = prelevata_kwh
    return immissione, prelievo


def _serie_completa(kwh_per_ora: dict, inizio: datetime, ore: int) -> array:
    """Un valore per ognuna delle `ore`: le ore mancanti prendono la media del membro in quell'ora del giorno
    (il suo profilo orario), zero se quell'ora del giorno non è mai stata letta."""
    letture_per_ora_del_giorno = [[] for _ in range(ORE_GIORNO)]
    for ora, kwh in kwh_per_ora.items():
        letture_per_ora_del_giorno[(inizio.hour + ora) % ORE_GIORNO].append(kwh)
    profilo = [statistics.fmean(letture) if letture else 0.0 for letture in letture_per_ora_del_giorno]
    return array("d", (kwh_per_ora.get(ora, profilo[(inizio.hour + ora) % ORE_GIORNO]) for ora in range(ore)))


def _serie_oraria(membro: dict, inizio_predefinito: datetime | None) -> SerieOraria | None:
    """La serie `last_tick_kwh` di un membro, ripulita e senza buchi. None se la serie non dichiara un numero
    di ore credibile o se non si sa quando comincia (`inizio_predefinito` vale quando la serie non lo dice)."""
    ultimo_turno_kwh = come_dict(membro.get("last_tick_kwh"))
    inizio = _istante(ultimo_turno_kwh.get("inizio")) or inizio_predefinito
    ore = int(_numero_finito(ultimo_turno_kwh.get("ore")))
    if inizio is None or ore <= 0 or ore > ORE_SERIE_MAX:
        return None
    immissione, prelievo = _letture_per_ora(come_lista(ultimo_turno_kwh.get("serie")), ore)
    immissione, prelievo = _togli_fuori_scala(immissione), _togli_fuori_scala(prelievo)
    return SerieOraria(inizio, _serie_completa(immissione, inizio, ore), _serie_completa(prelievo, inizio, ore))


# ---------------------------------------------------------------- la partita registrata

@dataclass
class Turno:
    """Riassunto di un'osservazione (nota, avvisi e motivo non si leggono)."""
    tick: int
    inizio: datetime | None    # `tick_start`
    fine: datetime | None      # `tick_end`
    cassa: int                 # centesimi
    debito: int                # centesimi
    movimenti: dict            # voce -> centesimi, i movimenti del periodo appena chiuso
    entrati: list              # (id, bonus in euro) di chi è entrato nel periodo appena chiuso
    membri: dict               # id -> (categoria, tipo)
    estratti: dict             # mese -> totali ufficiali della CER (`cer_totali`) dei mesi già saldati
    da_inizio_anno: dict       # `year_to_date`
    candidati: dict            # id -> (categoria, tipo)
    fido: float                # euro


class KwhFasce(NamedTuple):
    """kWh immessi e prelevati, una voce per ognuna delle `FASCE` fasce orarie."""
    immissione: list
    prelievo: list


class KwhMembro(NamedTuple):
    """kWh per fascia di un membro in un mese, con la categoria e il tipo che aveva."""
    categoria: str
    tipo: object
    immissione: list
    prelievo: list


def _kwh_fasce_a_zero() -> KwhFasce:
    """Un accumulatore nuovo, con tutte le fasce a zero."""
    return KwhFasce([0.0] * FASCE, [0.0] * FASCE)


@dataclass
class Periodo:
    """kWh dei membri nel tempo fra un'osservazione e la successiva (non ancora tarati sui totali ufficiali)."""
    tick: int                  # turno della decisione che governa il periodo
    inizio: datetime
    ore: int
    kwh_per_fascia: dict = field(default_factory=dict)    # (mese, categoria) -> KwhFasce di tutti i membri
    kwh_per_membro: dict = field(default_factory=dict)    # id -> {mese: KwhMembro}
    ore_per_mese: dict = field(default_factory=dict)      # mese -> ore del periodo che cadono in quel mese
    immissione_ora: array = field(default_factory=lambda: array("d"))   # kWh di tutta la CER, ora per ora
    prelievo_ora: array = field(default_factory=lambda: array("d"))
    serie_imprese: dict = field(default_factory=dict)     # id -> (immissione, prelievo) orari delle imprese


def _periodo_vuoto(tick: int, inizio: datetime, ore: int) -> Periodo:
    """Un periodo senza kWh, con le sue ore già ripartite fra i mesi."""
    periodo = Periodo(tick=tick, inizio=inizio, ore=ore, immissione_ora=array("d", [0.0] * ore),
                      prelievo_ora=array("d", [0.0] * ore))
    for ora in range(periodo.ore):
        mese = (inizio + timedelta(hours=ora)).month - 1
        periodo.ore_per_mese[mese] = periodo.ore_per_mese.get(mese, 0) + 1
    return periodo


def _aggiungi_membro(periodo: Periodo, membro: dict, serie: SerieOraria) -> None:
    """Somma al periodo i kWh orari di un membro: per mese e fascia, ora per ora e, per le imprese, la serie
    intera (serve a stimare la condivisa che si perde se se ne vanno)."""
    categoria = _categoria_valida(membro.get("category"))
    # la serie di un membro può cominciare qualche ora prima o dopo quella che ha fissato l'inizio del periodo
    scarto_ore = int((serie.inizio - periodo.inizio).total_seconds() // 3600)
    kwh_per_mese: dict = {}
    for ora in range(len(serie.immissione)):
        istante = serie.inizio + timedelta(hours=ora)
        kwh_mese = kwh_per_mese.setdefault(istante.month - 1, _kwh_fasce_a_zero())
        fascia = istante.hour // ORE_FASCIA
        kwh_mese.immissione[fascia] += serie.immissione[ora]
        kwh_mese.prelievo[fascia] += serie.prelievo[ora]
        ora_del_periodo = ora + scarto_ore
        if 0 <= ora_del_periodo < periodo.ore:
            periodo.immissione_ora[ora_del_periodo] += serie.immissione[ora]
            periodo.prelievo_ora[ora_del_periodo] += serie.prelievo[ora]
    for mese, kwh_mese in kwh_per_mese.items():
        totale = periodo.kwh_per_fascia.setdefault((mese, categoria), _kwh_fasce_a_zero())
        for fascia in range(FASCE):
            totale.immissione[fascia] += kwh_mese.immissione[fascia]
            totale.prelievo[fascia] += kwh_mese.prelievo[fascia]
        periodo.kwh_per_membro.setdefault(membro["id"], {})[mese] = KwhMembro(
            categoria, membro.get("type"), kwh_mese.immissione, kwh_mese.prelievo)
    if categoria == "impresa" and scarto_ore == 0 and len(serie.immissione) == periodo.ore:
        periodo.serie_imprese[membro["id"]] = (serie.immissione, serie.prelievo)


class Partita:
    """Una partita registrata, letta una volta dai file della sua cartella (`match_start.json`, `tick_NNN.json`,
    `decisione_NNN.json`, `diario_NNN.json`).

    - `ticks`: i turni registrati, in ordine; `turni[tick]`: il riassunto dell'osservazione (`Turno`).
    - `decisioni_giocate[tick]`, `diari[tick]`: decisione inviata e diario del turno, dove ci sono.
    - `periodi[tick]`: i kWh del periodo che segue l'osservazione `tick` (`Periodo`), letti dalla successiva.
    - `listini_registrati[tick]`: il listino in vigore in quel periodo, com'è nell'osservazione successiva.
    - `saldi[mese]`: il turno alla cui osservazione il mese risulta saldato per la prima volta.
    - `fattori[mese]`: taratura (immissione, prelievo) dei kWh delle serie sui totali ufficiali del mese.
    """

    def __init__(self, cartella):
        self.cartella = Path(cartella)
        file_match_start = self.cartella / "match_start.json"
        self.match_start = json.loads(file_match_start.read_text()) if file_match_start.exists() else None
        self.file_turni = {int(file.stem.split("_")[1]): file for file in sorted(self.cartella.glob("tick_*.json"))}
        self.ticks = sorted(self.file_turni)
        self.decisioni_giocate, self.diari = {}, {}
        self._leggi_decisioni_e_diari()
        self.turni, self.periodi, self.listini_registrati = {}, {}, {}
        self._leggi_turni_e_periodi()
        self.saldi = {}
        for tick in self.ticks:
            for mese in self.turni[tick].estratti:
                self.saldi.setdefault(mese, tick)
        self._taratura()

    def _leggi_decisioni_e_diari(self) -> None:
        for tick in self.ticks:
            file_decisione = self.cartella / f"decisione_{tick:03d}.json"
            if file_decisione.exists():
                self.decisioni_giocate[tick] = json.loads(file_decisione.read_text())
            file_diario = self.cartella / f"diario_{tick:03d}.json"
            if file_diario.exists():
                self.diari[tick] = json.loads(file_diario.read_text())

    def _leggi_turni_e_periodi(self) -> None:
        """Di ogni osservazione tiene il riassunto; listino e kWh che porta sono quelli del periodo prima."""
        inizio_turno_prima = None
        for tick in self.ticks:
            obs = self.osservazione(tick)
            self.turni[tick] = self._riassumi(obs)
            if tick - 1 in self.turni:
                self.listini_registrati[tick - 1] = come_dict(come_dict(obs.get("cer")).get("listino"))
                self.periodi[tick - 1] = self._periodo(obs, tick - 1, inizio_turno_prima)
            inizio_turno_prima = self.turni[tick].inizio
            del obs   # un'osservazione pesa: si libera prima di leggere la successiva

    def osservazione(self, tick: int) -> dict:
        """L'osservazione del turno, riletta dal file (ogni chiamata ritorna una copia nuova)."""
        return json.loads(self.file_turni[tick].read_text())

    def _riassumi(self, obs: dict) -> Turno:
        cer = come_dict(obs.get("cer"))
        ultimo_turno = come_dict(cer.get("last_tick"))
        estratti = {}
        for estratto in come_lista(cer.get("estratti_mensili")):
            estratto = come_dict(estratto)
            if isinstance(estratto.get("month"), int):
                estratti[estratto["month"]] = {chiave: _numero_finito(valore)
                                               for chiave, valore in come_dict(estratto.get("cer_totali")).items()}
        limiti_match_start = come_dict(come_dict(self.match_start).get("limits"))
        return Turno(
            tick=int(_numero_finito(obs.get("tick"))),
            inizio=_istante(obs.get("tick_start")),
            fine=_istante(obs.get("tick_end")),
            cassa=int(_numero_finito(cer.get("cash_cents"))),
            debito=int(_numero_finito(cer.get("debt_cents"))),
            movimenti={voce: int(_numero_finito(cent))
                       for voce, cent in come_dict(ultimo_turno.get("movimenti_cents")).items()},
            entrati=[(entrato.get("id"), _numero_finito(entrato.get("bonus_eur")))
                     for entrato in come_lista(ultimo_turno.get("entrati")) if isinstance(entrato, dict)],
            membri=_categoria_e_tipo_per_id(come_lista(cer.get("members"))),
            estratti=estratti,
            da_inizio_anno={chiave: _numero_finito(valore)
                            for chiave, valore in come_dict(cer.get("year_to_date")).items()},
            candidati=_categoria_e_tipo_per_id(come_lista(come_dict(obs.get("market")).get("candidates"))),
            fido=_numero_finito(come_dict(obs.get("limits")).get("fido_eur"),
                                _numero_finito(limiti_match_start.get("fido_eur"))))

    def _periodo(self, obs: dict, tick: int, inizio_predefinito: datetime | None) -> Periodo:
        """Il periodo `tick` dalle serie orarie dei membri di `obs` (l'osservazione del turno dopo). Inizio e
        durata sono quelli della prima serie leggibile."""
        periodo = None
        for membro in come_lista(come_dict(obs.get("cer")).get("members")):
            if not isinstance(membro, dict) or not isinstance(membro.get("id"), str):
                continue
            serie = _serie_oraria(membro, inizio_predefinito)
            if serie is None:
                continue
            if periodo is None:
                periodo = _periodo_vuoto(tick, serie.inizio, len(serie.immissione))
            _aggiungi_membro(periodo, membro, serie)
        if periodo is None:
            return Periodo(tick=tick, inizio=inizio_predefinito or datetime(ANNO_IGNOTO, 1, 1), ore=0)
        return periodo

    def _taratura(self) -> None:
        """Per ogni mese saldato, il rapporto fra i totali ufficiali della CER e i kWh sommati dalle serie
        (immissione e prelievo), tenuto fra `TARATURA_MIN` e `TARATURA_MAX`; per gli altri mesi vale la
        mediana (`fattore_tipico`)."""
        kwh_delle_serie: dict = {}   # mese -> [immissione, prelievo]
        for periodo in self.periodi.values():
            for (mese, _categoria), kwh in periodo.kwh_per_fascia.items():
                somma = kwh_delle_serie.setdefault(mese, [0.0, 0.0])
                somma[0] += sum(kwh.immissione)
                somma[1] += sum(kwh.prelievo)
        self.fattori = {}
        for mese, tick in self.saldi.items():
            ufficiali = self.turni[tick].estratti[mese]
            immessa_kwh, prelevata_kwh = kwh_delle_serie.get(mese, [0.0, 0.0])
            fattore_immissione = ufficiali.get("immessa_kwh", 0.0) / immessa_kwh if immessa_kwh > 0 else 1.0
            fattore_prelievo = ufficiali.get("prelevata_kwh", 0.0) / prelevata_kwh if prelevata_kwh > 0 else 1.0
            self.fattori[mese] = (min(max(fattore_immissione, TARATURA_MIN), TARATURA_MAX),
                                  min(max(fattore_prelievo, TARATURA_MIN), TARATURA_MAX))
        if self.fattori:
            self.fattore_tipico = (statistics.median(fattore[0] for fattore in self.fattori.values()),
                                   statistics.median(fattore[1] for fattore in self.fattori.values()))
        else:
            self.fattore_tipico = (1.0, 1.0)

    def fattore(self, mese: int) -> tuple[float, float]:
        """Taratura (immissione, prelievo) dei kWh del mese: quella misurata, o la tipica se non è saldato."""
        return self.fattori.get(mese, self.fattore_tipico)

    @property
    def anno(self) -> int:
        """L'anno in cui comincia la partita (`ANNO_IGNOTO` se il primo turno non ha una data leggibile)."""
        inizio_partita = self.turni[self.ticks[0]].inizio
        return inizio_partita.year if inizio_partita else ANNO_IGNOTO

    def periodo_decisione(self, tick: int) -> tuple[datetime | None, datetime | None]:
        """Inizio (compreso) e fine (esclusa) del tempo governato dalla decisione del turno: fino all'inizio
        del turno dopo, o fino all'ora dopo `tick_end` se è l'ultimo turno registrato."""
        turno = self.turni[tick]
        if tick + 1 in self.turni and self.turni[tick + 1].inizio:
            return turno.inizio, self.turni[tick + 1].inizio
        return turno.inizio, (turno.fine + timedelta(hours=1)) if turno.fine else None


@lru_cache(maxsize=PARTITE_IN_MEMORIA)
def carica(cartella: str) -> Partita:
    """La partita di una cartella, letta una volta sola (le ultime `PARTITE_IN_MEMORIA` restano in memoria)."""
    return Partita(cartella)


def partita(cartella_o_partita) -> Partita:
    """Accetta una `Partita` già letta oppure il percorso della sua cartella."""
    if isinstance(cartella_o_partita, Partita):
        return cartella_o_partita
    return carica(str(Path(cartella_o_partita).resolve()))


# ---------------------------------------------------------------- (a) ricostruzione

def _somma_movimenti(movimenti: dict, voci_escluse: tuple) -> int:
    """Somma in centesimi dei movimenti di un turno, tranne le voci escluse."""
    return sum(cent for voce, cent in movimenti.items() if voce not in voci_escluse)


def _sociale_deciso(decisione) -> float:
    """Il versamento al fondo sociale di una decisione, in euro (0 se manca o non è leggibile)."""
    return _numero_finito(come_dict(decisione).get("sociale_eur"))


def ricostruisci(cartella) -> dict:
    """Cassa registrata contro cassa ricostruita, per turno (centesimi).

    Ritorna `righe` (una per turno: le due casse, la differenza, il sociale versato secondo i movimenti e
    quello deciso al turno prima, in euro), `max_differenza_cent` e `turni`."""
    registrata = partita(cartella)
    righe, cassa_ricostruita, sociale_deciso_prima_eur, max_differenza = [], None, 0.0, 0
    for tick in registrata.ticks:
        turno = registrata.turni[tick]
        if cassa_ricostruita is None:
            cassa_ricostruita = turno.cassa
        else:
            cassa_ricostruita += (_somma_movimenti(turno.movimenti, VOCI_FUORI_RICOSTRUZIONE)
                                  - round(sociale_deciso_prima_eur * 100))
        differenza = turno.cassa - cassa_ricostruita
        max_differenza = max(max_differenza, abs(differenza))
        righe.append({"tick": tick, "cassa_registrata": turno.cassa, "cassa_ricostruita": cassa_ricostruita,
                      "differenza": differenza,
                      "sociale_versato_eur": -turno.movimenti.get("sociale", 0) / 100,
                      "sociale_deciso_prima_eur": sociale_deciso_prima_eur})
        sociale_deciso_prima_eur = _sociale_deciso(registrata.decisioni_giocate.get(tick))
    return {"righe": righe, "max_differenza_cent": max_differenza, "turni": len(righe)}


# ---------------------------------------------------------------- (b) modello dei premi

def _listino_in_vigore(decisione, registrata: Partita, tick: int) -> dict:
    """Il listino del periodo `tick`: quello della decisione data, se ne ha uno; altrimenti quello della
    decisione giocata; altrimenti quello che l'osservazione successiva riporta."""
    if isinstance(decisione, dict) and isinstance(decisione.get("listino"), dict):
        return decisione["listino"]
    if tick in registrata.decisioni_giocate:
        return come_dict(registrata.decisioni_giocate[tick].get("listino"))
    return registrata.listini_registrati.get(tick, {})


def _prezzi_canale(voci_categoria: dict, canale: str) -> list[float]:
    """I prezzi in €/kWh di un canale ("immissione" o "prelievo"), uno per fascia: zero dove mancano."""
    return [_numero_finito(prezzo) for prezzo in (come_lista(voci_categoria.get(canale)) + [0.0] * FASCE)[:FASCE]]


def _prezzi(listino: dict, categoria: str) -> tuple[list[float], list[float]]:
    """Prezzi per fascia (immissione, prelievo) che il listino dà a una categoria."""
    voci_categoria = come_dict(come_dict(listino).get(categoria))
    return _prezzi_canale(voci_categoria, "immissione"), _prezzi_canale(voci_categoria, "prelievo")


def _importo_eur(prezzi: list, kwh: list) -> float:
    """Σ fasce prezzo × kWh."""
    return sum(prezzi[fascia] * kwh[fascia] for fascia in range(FASCE))


def _kwh_senza_esclusi(periodo: Periodo, mese: int, categoria: str, kwh: KwhFasce, escludi) -> tuple[list, list]:
    """Copia dei kWh per fascia (immissione, prelievo) di una categoria in un mese, tolti i membri esclusi."""
    immissione, prelievo = list(kwh.immissione), list(kwh.prelievo)
    for id_membro in escludi:
        kwh_membro = periodo.kwh_per_membro.get(id_membro, {}).get(mese)
        if kwh_membro and kwh_membro.categoria == categoria:
            for fascia in range(FASCE):
                immissione[fascia] -= kwh_membro.immissione[fascia]
                prelievo[fascia] -= kwh_membro.prelievo[fascia]
    return immissione, prelievo


def premi_periodo_mese(registrata: Partita, tick: int, listino: dict, escludi=frozenset()) -> dict:
    """Premi in euro che il modello attribuisce al periodo `tick` col listino dato, divisi per mese
    (`mese -> euro`): prezzo × kWh tarati di immissione e prelievo, senza i membri di `escludi`."""
    periodo = registrata.periodi.get(tick)
    if periodo is None:
        return {}
    premi_eur: dict = {}
    for (mese, categoria), kwh in periodo.kwh_per_fascia.items():
        prezzi_immissione, prezzi_prelievo = _prezzi(listino, categoria)
        fattore_immissione, fattore_prelievo = registrata.fattore(mese)
        immissione_kwh, prelievo_kwh = _kwh_senza_esclusi(periodo, mese, categoria, kwh, escludi)
        premi_eur[mese] = premi_eur.get(mese, 0.0) \
            + fattore_immissione * _importo_eur(prezzi_immissione, immissione_kwh) \
            + fattore_prelievo * _importo_eur(prezzi_prelievo, prelievo_kwh)
    return premi_eur


def premio_medio_tipo(registrata: Partita, tick: int, listino: dict, tipo) -> dict:
    """Premio medio in euro di un membro del tipo dato nel periodo `tick`, per mese (`mese -> euro`): è quello
    che si attribuisce a chi entra solo nello scenario "tutte le offerte accettate"."""
    periodo = registrata.periodi.get(tick)
    somma_e_membri: dict = {}   # mese -> [premi in euro, numero di membri]
    for kwh_dei_mesi in (periodo.kwh_per_membro.values() if periodo else []):
        for mese, kwh_membro in kwh_dei_mesi.items():
            if kwh_membro.tipo != tipo:
                continue
            prezzi_immissione, prezzi_prelievo = _prezzi(listino, kwh_membro.categoria)
            fattore_immissione, fattore_prelievo = registrata.fattore(mese)
            accumulo = somma_e_membri.setdefault(mese, [0.0, 0])
            accumulo[0] += fattore_immissione * _importo_eur(prezzi_immissione, kwh_membro.immissione) \
                + fattore_prelievo * _importo_eur(prezzi_prelievo, kwh_membro.prelievo)
            accumulo[1] += 1
    return {mese: somma_eur / membri for mese, (somma_eur, membri) in somma_e_membri.items() if membri}


def premi_modello(cartella, decisioni: dict | None = None) -> dict:
    """Premi per mese: modello (decisioni None = giocate) e veri dai saldi registrati.

    Ritorna `stima` e `veri`, due dizionari `mese -> euro`."""
    registrata = partita(cartella)
    stima: dict = {}
    for tick in registrata.periodi:
        listino = _listino_in_vigore((decisioni or {}).get(tick), registrata, tick)
        _somma_per_mese(stima, premi_periodo_mese(registrata, tick, listino))
    veri = {mese: -registrata.turni[tick_saldo].movimenti.get("premio", 0) / 100
            for mese, tick_saldo in registrata.saldi.items()}
    return {"stima": stima, "veri": veri}


# ---------------------------------------------------------------- (b) scenari, condivisa, incentivo

@dataclass
class Scenario:
    """Un "e se": cosa cambia rispetto alla partita registrata, oltre alle decisioni."""
    nome: str = "base"
    acconto_fattore: dict = field(default_factory=dict)   # mese (da 0) -> fattore sull'acconto
    uscite: dict = field(default_factory=dict)            # id -> tick da cui è fuori
    tutte_accettate: bool = False                         # ogni offerta nuova a un candidato vero viene accettata
    accettate_fino_al: date | None = None                 # ... ma solo fino a questo giorno (None = tutto l'anno)


def pavimento(cfg: config.Config, giorno: date) -> float:
    """La cassa minima ammessa quel giorno, in euro: −`PONTE_FIDO_INIZIO_EUR` fino a `PONTE_FINO_AL`
    (mese-giorno) compreso, poi zero. Se la data del ponte non si legge, il ponte finisce il primo gennaio."""
    try:
        mese, giorno_del_mese = (int(parte) for parte in str(cfg.PONTE_FINO_AL).split("-")[:2])
        limite = date(giorno.year, mese, giorno_del_mese)
    except (ValueError, TypeError):
        limite = date(giorno.year, 1, 1)
    return -cfg.PONTE_FIDO_INIZIO_EUR if giorno <= limite else 0.0


def _bonus_offerti(decisione) -> dict:
    """id del candidato -> bonus in euro, per le offerte di una decisione."""
    return {offerta.get("candidate_id"): _numero_finito(offerta.get("bonus_eur"))
            for offerta in come_lista(come_dict(decisione).get("offerte")) if isinstance(offerta, dict)}


def _tariffe_permanenza(decisione) -> dict:
    """categoria -> premio di permanenza in €/mese per membro, secondo una decisione."""
    permanenza = come_dict(come_dict(decisione).get("permanenza"))
    return {"non_impresa": _numero_finito(permanenza.get("non_impresa_eur_mese")),
            "impresa": _numero_finito(permanenza.get("impresa_eur_mese"))}


def _condivisa_kwh(periodo: Periodo) -> float:
    """Energia condivisa del periodo: ora per ora, il minore fra immissione e prelievo di tutta la CER."""
    return sum(min(periodo.immissione_ora[ora], periodo.prelievo_ora[ora]) for ora in range(periodo.ore))


def _condivisa_senza_kwh(periodo: Periodo, immissione_tolta, prelievo_tolto) -> float:
    """Energia condivisa del periodo se alla CER si tolgono, ora per ora, i kWh dati."""
    return sum(min(max(0.0, periodo.immissione_ora[ora] - immissione_tolta[ora]),
                   max(0.0, periodo.prelievo_ora[ora] - prelievo_tolto[ora]))
               for ora in range(periodo.ore))


def _rapporto_condivisa(registrata: Partita, tick: int, usciti: set) -> float:
    """Quanta condivisa resta nel periodo `tick` senza le imprese uscite, come frazione di quella vera (1 se
    non esce nessuno o non c'è niente da misurare)."""
    periodo = registrata.periodi.get(tick)
    if periodo is None or periodo.ore == 0 or not usciti:
        return 1.0
    immissione_usciti, prelievo_usciti = array("d", [0.0] * periodo.ore), array("d", [0.0] * periodo.ore)
    for id_membro in usciti:
        serie = periodo.serie_imprese.get(id_membro)
        if serie:
            immissione, prelievo = serie
            for ora in range(periodo.ore):
                immissione_usciti[ora] += immissione[ora]
                prelievo_usciti[ora] += prelievo[ora]
    condivisa_vera = _condivisa_kwh(periodo)
    condivisa_rimasta = _condivisa_senza_kwh(periodo, immissione_usciti, prelievo_usciti)
    return condivisa_rimasta / condivisa_vera if condivisa_vera > 0 else 1.0


def contributo_condivisa(registrata: Partita, tick: int) -> dict:
    """Per ogni impresa del periodo `tick`: kWh di condivisa persi se se ne va da sola (`id -> kWh`)."""
    periodo = registrata.periodi.get(tick)
    if periodo is None:
        return {}
    condivisa_vera = _condivisa_kwh(periodo)
    return {id_membro: condivisa_vera - _condivisa_senza_kwh(periodo, immissione, prelievo)
            for id_membro, (immissione, prelievo) in periodo.serie_imprese.items()}


def incentivo_per_mese(registrata: Partita) -> dict:
    """Incentivo per mese dal cumulato, diviso sulle ore; ore non osservate al ritmo dell'ultimo turno.

    Ritorna `stima` e `veri` (dagli estratti dei mesi saldati), due dizionari `mese -> euro`."""
    stima: dict = {}
    cumulato_prima, ritmo_eur_ora = 0.0, 0.0
    for tick in registrata.ticks[1:]:
        cumulato = registrata.turni[tick].da_inizio_anno.get("incentivo_maturato", cumulato_prima)
        incentivo_periodo, cumulato_prima = cumulato - cumulato_prima, cumulato
        periodo = registrata.periodi.get(tick - 1)
        if periodo is None or periodo.ore == 0:
            continue
        for mese, ore in periodo.ore_per_mese.items():
            stima[mese] = stima.get(mese, 0.0) + incentivo_periodo * ore / periodo.ore
        ritmo_eur_ora = incentivo_periodo / periodo.ore
    inizio, fine = registrata.periodo_decisione(registrata.ticks[-1])
    for istante in _ore_fra(inizio, fine):
        stima[istante.month - 1] = stima.get(istante.month - 1, 0.0) + ritmo_eur_ora
    veri = {mese: registrata.turni[tick_saldo].estratti[mese].get("incentivo_maturato_eur", 0.0)
            for mese, tick_saldo in registrata.saldi.items()}
    return {"stima": stima, "veri": veri}


# ---------------------------------------------------------------- (b) simulazione

@dataclass
class _Ipotesi:
    """Quello che `simula` mette a confronto col giocato: decisioni alternative, configurazione e scenario."""
    registrata: Partita
    decisioni: dict      # tick -> decisione alternativa; dove manca vale quella giocata
    cfg: config.Config
    scenario: Scenario

    def decisione(self, tick: int):
        """La decisione del turno: quella alternativa se c'è, altrimenti quella giocata (None se manca)."""
        return self.decisioni.get(tick, self.registrata.decisioni_giocate.get(tick))

    def listino(self, tick: int) -> dict:
        """Il listino in vigore nel periodo `tick` secondo l'ipotesi."""
        return _listino_in_vigore(self.decisione(tick), self.registrata, tick)

    def usciti_al(self, tick: int) -> frozenset:
        """I membri che lo scenario vuole già fuori nel periodo `tick`."""
        return frozenset(id_membro for id_membro, tick_uscita in self.scenario.uscite.items()
                         if tick >= tick_uscita)


class _Ipotetico(NamedTuple):
    """Un candidato che entra solo nello scenario "tutte le offerte accettate"."""
    tick_ingresso: int
    categoria: str
    tipo: object


@dataclass
class _RateBonus:
    """Rate dei bonus d'ingresso per mese di saldo (`mese -> euro`)."""
    vere_eur: dict = field(default_factory=dict)         # coi bonus pagati davvero
    differenza_eur: dict = field(default_factory=dict)   # in più (o in meno) coi bonus delle decisioni nuove
    ipotetici: list = field(default_factory=list)        # chi entra solo nello scenario (`_Ipotetico`)


@dataclass
class _AccontoDopoUscite:
    """Frazione dell'acconto che resta se le imprese dello scenario escono: il rapporto fra la condivisa senza
    di loro e quella vera (1 = nessuna uscita)."""
    per_mese: dict = field(default_factory=dict)   # mese -> rapporto, media sulle ore dei periodi del mese
    ultimo: float = 1.0                            # rapporto dell'ultimo periodo: vale per i mesi non osservati


@dataclass
class _VociRicalcolate:
    """Le voci del conto che dipendono dalle decisioni e dallo scenario, calcolate prima di scorrere i turni."""
    premi_giocati_eur: dict      # mese -> premi del modello col listino giocato
    premi_nuovi_eur: dict        # mese -> premi del modello col listino nuovo, senza i membri usciti
    premi_ipotetici_eur: dict    # mese -> premi di chi entra solo nello scenario
    rate: _RateBonus
    acconto_dopo_uscite: _AccontoDopoUscite

    def differenza_premi_eur(self, mese: int) -> float:
        """Premi in più (o in meno) del mese rispetto al giocato."""
        return self.premi_nuovi_eur.get(mese, 0.0) - self.premi_giocati_eur.get(mese, 0.0) \
            + self.premi_ipotetici_eur.get(mese, 0.0)


@dataclass
class _Conto:
    """Il conto simulato dopo i turni scorsi."""
    cassa_cent: list = field(default_factory=list)   # la cassa simulata a ogni turno, in centesimi
    sociale_pagato_eur: float = 0.0
    premi_pagati_eur: float = 0.0


def _premi_giocati_e_nuovi(ipotesi: _Ipotesi) -> tuple[dict, dict]:
    """Premi del modello per mese col listino giocato e con quello dell'ipotesi (senza i membri usciti)."""
    registrata = ipotesi.registrata
    premi_giocati, premi_nuovi = {}, {}
    for tick in registrata.periodi:
        listino_giocato = _listino_in_vigore(registrata.decisioni_giocate.get(tick), registrata, tick)
        _somma_per_mese(premi_giocati, premi_periodo_mese(registrata, tick, listino_giocato))
        _somma_per_mese(premi_nuovi,
                        premi_periodo_mese(registrata, tick, ipotesi.listino(tick), ipotesi.usciti_al(tick)))
    return premi_giocati, premi_nuovi


def _aggiungi_rate(rate_per_mese: dict, mese_ingresso: int, bonus_eur: float) -> None:
    """Divide un bonus in rate uguali sui saldi del mese d'ingresso e dei successivi."""
    for rata in range(RATE_BONUS):
        mese = mese_ingresso + rata
        rate_per_mese[mese] = rate_per_mese.get(mese, 0.0) + bonus_eur / RATE_BONUS


def _rate_dei_bonus(ipotesi: _Ipotesi) -> _RateBonus:
    """Rate dei bonus di chi è entrato davvero (col bonus della decisione nuova, se questa gli fa un'offerta) e,
    nello scenario "tutte le offerte accettate", di ogni altro candidato vero che riceve un'offerta nuova."""
    registrata, scenario = ipotesi.registrata, ipotesi.scenario
    rate = _RateBonus()
    for tick in registrata.ticks:
        if tick - 1 not in registrata.turni:
            continue
        turno, turno_prima = registrata.turni[tick], registrata.turni[tick - 1]
        if not turno_prima.inizio:
            continue
        mese_ingresso = turno_prima.inizio.month - 1
        bonus_offerti = _bonus_offerti(ipotesi.decisione(tick - 1))
        id_entrati = {id_membro for id_membro, _bonus in turno.entrati}
        for id_membro, bonus_vero in turno.entrati:
            bonus_nuovo = bonus_offerti.get(id_membro, bonus_vero)
            _aggiungi_rate(rate.vere_eur, mese_ingresso, bonus_vero)
            _aggiungi_rate(rate.differenza_eur, mese_ingresso, bonus_nuovo - bonus_vero)
        if scenario.tutte_accettate and (scenario.accettate_fino_al is None
                                         or turno_prima.inizio.date() <= scenario.accettate_fino_al):
            for id_candidato, bonus in bonus_offerti.items():
                if id_candidato in id_entrati or id_candidato not in turno_prima.candidati:
                    continue
                _aggiungi_rate(rate.differenza_eur, mese_ingresso, bonus)
                categoria, tipo = turno_prima.candidati[id_candidato]
                rate.ipotetici.append(_Ipotetico(tick, _categoria_valida(categoria), tipo))
    return rate


def _premi_degli_ipotetici(ipotesi: _Ipotesi, ipotetici: list) -> dict:
    """Premi per mese di chi entra solo nello scenario: dal suo ingresso, il premio medio del suo tipo."""
    registrata = ipotesi.registrata
    premi_eur: dict = {}
    for ipotetico in ipotetici:
        for tick in registrata.periodi:
            if tick >= ipotetico.tick_ingresso:
                _somma_per_mese(premi_eur,
                                premio_medio_tipo(registrata, tick, ipotesi.listino(tick), ipotetico.tipo))
    return premi_eur


def _acconto_dopo_uscite(ipotesi: _Ipotesi) -> _AccontoDopoUscite:
    """Quanto acconto resta mese per mese con le uscite dello scenario (l'acconto segue la condivisa)."""
    registrata = ipotesi.registrata
    if not ipotesi.scenario.uscite:
        return _AccontoDopoUscite()
    ore_pesate, ore_totali, rapporto = {}, {}, 1.0
    for tick, periodo in registrata.periodi.items():
        rapporto = _rapporto_condivisa(registrata, tick, set(ipotesi.usciti_al(tick)))
        for mese, ore in periodo.ore_per_mese.items():
            ore_pesate[mese] = ore_pesate.get(mese, 0.0) + ore * rapporto
            ore_totali[mese] = ore_totali.get(mese, 0.0) + ore
    per_mese = {mese: ore_pesate[mese] / ore_totali[mese] for mese in ore_pesate if ore_totali[mese] > 0}
    return _AccontoDopoUscite(per_mese=per_mese, ultimo=rapporto)


def _ricalcola_voci(ipotesi: _Ipotesi) -> _VociRicalcolate:
    """Premi, rate dei bonus e acconto dell'ipotesi, mese per mese."""
    premi_giocati, premi_nuovi = _premi_giocati_e_nuovi(ipotesi)
    rate = _rate_dei_bonus(ipotesi)
    return _VociRicalcolate(premi_giocati_eur=premi_giocati, premi_nuovi_eur=premi_nuovi,
                            premi_ipotetici_eur=_premi_degli_ipotetici(ipotesi, rate.ipotetici), rate=rate,
                            acconto_dopo_uscite=_acconto_dopo_uscite(ipotesi))


def _tasso_sul_debito(cfg: config.Config) -> float:
    """Interesse di un mese per ogni centesimo di debito dopo il saldo, con `INTERESSE_MESE` = r: r / (1 − r)."""
    return cfg.INTERESSE_MESE / (1 - cfg.INTERESSE_MESE)


def _correggi_per_il_saldo(correzione_cent: float, ipotesi: _Ipotesi, voci: _VociRicalcolate, tick: int,
                           mese: int, differenza_premi_eur: float) -> float:
    """Toglie alla correzione di cassa del turno (centesimi) quello che il saldo di un mese costa in più
    rispetto al giocato: premi e rate dei bonus, acconto perso nello scenario, permanenza (differenza di
    tariffa sui membri veri, tariffa intera su usciti e ipotetici) e gestione di ipotetici e usciti."""
    registrata, cfg, scenario = ipotesi.registrata, ipotesi.cfg, ipotesi.scenario
    turno = registrata.turni[tick]
    decisione_prima = ipotesi.decisione(tick - 1)
    ipotetici = voci.rate.ipotetici

    correzione_cent -= 100 * (differenza_premi_eur + voci.rate.differenza_eur.get(mese, 0.0))
    acconto_che_resta = scenario.acconto_fattore.get(mese, 1.0) * voci.acconto_dopo_uscite.per_mese.get(mese, 1.0)
    correzione_cent -= (1 - acconto_che_resta) * turno.movimenti.get("acconto", 0)

    tariffe_nuove = _tariffe_permanenza(decisione_prima)
    tariffe_giocate = _tariffe_permanenza(registrata.decisioni_giocate.get(tick - 1, decisione_prima))
    membri = {categoria: 0 for categoria in CATEGORIE}
    for categoria, _tipo in turno.membri.values():
        membri[_categoria_valida(categoria)] += 1
    usciti = [id_membro for id_membro in ipotesi.usciti_al(tick - 1) if id_membro in turno.membri]
    entrati_ipotetici = {categoria: sum(1 for ipotetico in ipotetici
                                        if ipotetico.tick_ingresso <= tick and ipotetico.categoria == categoria)
                         for categoria in CATEGORIE}
    for categoria in CATEGORIE:
        usciti_categoria = sum(1 for id_membro in usciti
                               if _categoria_valida(turno.membri[id_membro][0]) == categoria)
        correzione_cent -= 100 * (membri[categoria] * (tariffe_nuove[categoria] - tariffe_giocate[categoria])
                                  - usciti_categoria * tariffe_nuove[categoria]
                                  + entrati_ipotetici[categoria] * tariffe_nuove[categoria])
    correzione_cent -= 100 * cfg.GESTIONE_MEMBRO_MESE * (sum(entrati_ipotetici.values()) - len(usciti))
    return correzione_cent


def _scorri_turni(ipotesi: _Ipotesi, voci: _VociRicalcolate, ticks: list) -> _Conto:
    """Cassa simulata turno per turno: la cassa di prima, più i movimenti registrati (tranne sociale, capitale
    e interesse), più la correzione per le voci che cambiano, meno il sociale deciso al turno prima, più
    l'interesse ricalcolato."""
    registrata, cfg = ipotesi.registrata, ipotesi.cfg
    conto = _Conto()
    for tick in ticks:
        turno = registrata.turni[tick]
        if not conto.cassa_cent:
            conto.cassa_cent.append(float(turno.cassa))   # il primo turno parte dalla cassa registrata
            continue
        sociale_eur = _sociale_deciso(ipotesi.decisione(tick - 1))
        conto.sociale_pagato_eur += sociale_eur
        movimenti = turno.movimenti
        ingressi_ipotetici = sum(1 for ipotetico in voci.rate.ipotetici if ipotetico.tick_ingresso == tick)
        correzione_cent = 100 * cfg.QUOTA_INGRESSO_EUR * ingressi_ipotetici
        mesi_saldati = [mese for mese, tick_saldo in registrata.saldi.items() if tick_saldo == tick]
        for mese in mesi_saldati:
            differenza_premi_eur = voci.differenza_premi_eur(mese)
            conto.premi_pagati_eur += -movimenti.get("premio", 0) / 100 + differenza_premi_eur
            correzione_cent = _correggi_per_il_saldo(correzione_cent, ipotesi, voci, tick, mese,
                                                     differenza_premi_eur)
        cassa_senza_interesse = conto.cassa_cent[-1] + _somma_movimenti(movimenti, VOCI_FUORI_SALDO) \
            + correzione_cent - round(sociale_eur * 100)
        interesse_cent = 0.0
        if mesi_saldati or "interesse" in movimenti:
            # l'interesse registrato, corretto per la differenza fra il debito simulato e quello vero
            interesse_vero = movimenti.get("interesse", 0)
            interesse_cent = interesse_vero - _tasso_sul_debito(cfg) * (
                max(0.0, -cassa_senza_interesse) - max(0.0, -(turno.cassa - interesse_vero)))
        conto.cassa_cent.append(cassa_senza_interesse + interesse_cent)
    return conto


def _premi_dei_mesi_non_saldati(ipotesi: _Ipotesi, voci: _VociRicalcolate, ultimo_mese_saldato: int) -> dict:
    """Premi per mese ancora da pagare dopo l'ultima osservazione: quelli del modello nei periodi osservati
    (anche degli ipotetici), più le ore dopo l'ultima osservazione al ritmo dell'ultimo periodo e al listino
    dell'ultima decisione."""
    registrata = ipotesi.registrata
    ultimo_tick = registrata.ticks[-1]
    premi_eur = {mese: premi for mese, premi in voci.premi_nuovi_eur.items() if mese > ultimo_mese_saldato}
    for mese, premi in voci.premi_ipotetici_eur.items():
        if mese > ultimo_mese_saldato:
            premi_eur[mese] = premi_eur.get(mese, 0.0) + premi
    inizio, fine = registrata.periodo_decisione(ultimo_tick)
    if registrata.periodi and inizio and fine:
        ultimo_periodo = max(registrata.periodi)
        ore_ultimo_periodo = registrata.periodi[ultimo_periodo].ore
        if ore_ultimo_periodo:
            premi_ultimo_periodo = premi_periodo_mese(registrata, ultimo_periodo, ipotesi.listino(ultimo_tick),
                                                      ipotesi.usciti_al(ultimo_tick))
            premi_eur_ora = sum(premi_ultimo_periodo.values()) / ore_ultimo_periodo
            for istante in _ore_fra(inizio, fine):
                premi_eur[istante.month - 1] = premi_eur.get(istante.month - 1, 0.0) + premi_eur_ora
    return premi_eur


def _membri_finali(ipotesi: _Ipotesi, ipotetici: list) -> dict:
    """categoria -> membri all'ultima osservazione, senza gli usciti dello scenario e con gli ipotetici."""
    registrata = ipotesi.registrata
    ultimo_tick = registrata.ticks[-1]
    usciti = ipotesi.usciti_al(ultimo_tick)
    membri = {categoria: 0 for categoria in CATEGORIE}
    for id_membro, (categoria, _tipo) in registrata.turni[ultimo_tick].membri.items():
        if id_membro not in usciti:
            membri[_categoria_valida(categoria)] += 1
    for ipotetico in ipotetici:
        membri[ipotetico.categoria] += 1
    return membri


def _saldi_dopo_ultima_decisione(ipotesi: _Ipotesi, voci: _VociRicalcolate, conto: _Conto) -> dict:
    """Saldi dopo l'ultima decisione (stimati), fino al mese in cui finisce la partita: le voci che `simula`
    aggiunge al risultato quando arriva in fondo."""
    registrata, cfg, scenario = ipotesi.registrata, ipotesi.cfg, ipotesi.scenario
    ultimo_tick = registrata.ticks[-1]
    ultima_decisione = ipotesi.decisione(ultimo_tick)
    ultimo_sociale_eur = _sociale_deciso(ultima_decisione)
    cassa_cent = conto.cassa_cent[-1] - round(ultimo_sociale_eur * 100)
    incentivo_eur = incentivo_per_mese(registrata)["stima"]
    ultimo_mese_saldato = max(registrata.saldi) if registrata.saldi else -1
    _inizio, fine = registrata.periodo_decisione(ultimo_tick)
    ultimo_mese = (fine - timedelta(hours=1)).month - 1 if fine else ultimo_mese_saldato
    premi_da_pagare_eur = _premi_dei_mesi_non_saldati(ipotesi, voci, ultimo_mese_saldato)
    membri = _membri_finali(ipotesi, voci.rate.ipotetici)
    tariffe = _tariffe_permanenza(ultima_decisione)
    gestione = cfg.GESTIONE_FISSA_MESE + cfg.GESTIONE_MEMBRO_MESE * sum(membri.values())
    permanenza = sum(membri[categoria] * tariffe[categoria] for categoria in CATEGORIE)
    premi_pagati_eur = conto.premi_pagati_eur
    saldi_stimati = []
    for mese in range(ultimo_mese_saldato + 1, ultimo_mese + 1):
        acconto = cfg.QUOTA_ACCONTO * incentivo_eur.get(mese, 0.0) * scenario.acconto_fattore.get(mese, 1.0) \
            * voci.acconto_dopo_uscite.per_mese.get(mese, voci.acconto_dopo_uscite.ultimo)
        premi = premi_da_pagare_eur.get(mese, 0.0)
        rate = voci.rate.vere_eur.get(mese, 0.0) + voci.rate.differenza_eur.get(mese, 0.0)
        saldo = acconto - premi - gestione - permanenza - rate
        cassa_cent += 100 * saldo
        interesse_cent = _tasso_sul_debito(cfg) * max(0.0, -cassa_cent)
        cassa_cent -= interesse_cent
        premi_pagati_eur += premi
        saldi_stimati.append({"mese": mese + 1, "acconto": round(acconto, 2), "premi": round(premi, 2),
                              "gestione": round(gestione, 2), "permanenza": round(permanenza, 2),
                              "rate_bonus": round(rate, 2), "interessi": round(interesse_cent / 100, 2),
                              "saldo": round(saldo - interesse_cent / 100, 2)})
    incentivo_anno_eur = sum(incentivo_eur.values())
    return {"sociale_totale_eur": conto.sociale_pagato_eur + ultimo_sociale_eur, "saldi_stimati": saldi_stimati,
            "cassa_fine_anno_eur": cassa_cent / 100, "premi_totali_stimati_eur": premi_pagati_eur,
            "incentivo_anno_stimato_eur": incentivo_anno_eur,
            "conguaglio_stimato_eur": (1 - cfg.QUOTA_ACCONTO) * incentivo_anno_eur}


def simula(cartella, decisioni: dict | None = None, cfg: config.Config | None = None,
           scenario: Scenario | None = None, fino_a: int | None = None) -> dict:
    """Cassa per turno con decisioni alternative (tick -> decisione; mancanti = giocate) e uno scenario.
    fino_a=t: si ferma alla cassa del turno t (il ciclo chiuso conosce solo le decisioni < t).

    Ritorna `cassa_eur` (una voce per ognuno dei `ticks`), `sociale_pagato_eur` e `premi_pagati_eur` fino
    all'ultimo turno; se arriva in fondo alla partita aggiunge i saldi stimati dopo l'ultima decisione:
    `sociale_totale_eur`, `saldi_stimati`, `cassa_fine_anno_eur`, `premi_totali_stimati_eur`,
    `incentivo_anno_stimato_eur` e `conguaglio_stimato_eur` (che arriva dopo e non è nella cassa)."""
    registrata = partita(cartella)
    ipotesi = _Ipotesi(registrata=registrata, decisioni=decisioni or {}, cfg=cfg or config.C,
                       scenario=scenario or Scenario())
    ticks = [tick for tick in registrata.ticks if fino_a is None or tick <= fino_a]
    voci = _ricalcola_voci(ipotesi)
    conto = _scorri_turni(ipotesi, voci, ticks)
    esito = {"cassa_eur": [cent / 100 for cent in conto.cassa_cent], "ticks": ticks,
             "sociale_pagato_eur": conto.sociale_pagato_eur, "premi_pagati_eur": conto.premi_pagati_eur}
    if fino_a is not None and fino_a < registrata.ticks[-1]:
        return esito
    esito.update(_saldi_dopo_ultima_decisione(ipotesi, voci, conto))
    return esito


class _PuntoCassa(NamedTuple):
    turno: object      # il tick, oppure "fine" per la cassa dopo i saldi stimati
    giorno: date
    cassa_eur: float


def indicatori(cartella, simulazione: dict, cfg: config.Config | None = None) -> dict:
    """Cassa minima, sotto il pavimento (−PONTE_FIDO_INIZIO_EUR fino a PONTE_FINO_AL, poi 0), sotto metà fido,
    cassa a fine anno, sul risultato di `simula`. La cassa di un turno è datata al giorno prima del suo
    inizio (dopo i movimenti del periodo precedente)."""
    registrata = partita(cartella)
    cfg = cfg or config.C
    fido = max((registrata.turni[tick].fido for tick in registrata.ticks), default=0.0)
    punti = []
    for indice, (tick, cassa_eur) in enumerate(zip(simulazione["ticks"], simulazione["cassa_eur"])):
        inizio = registrata.turni[tick].inizio
        giorno = inizio.date() if inizio else date(registrata.anno, 1, 1)
        punti.append(_PuntoCassa(tick, giorno - timedelta(days=1) if indice else giorno, cassa_eur))
    if "cassa_fine_anno_eur" in simulazione:
        _inizio, fine = registrata.periodo_decisione(registrata.ticks[-1])
        ultimo_giorno = (fine - timedelta(hours=1)).date() if fine else date(registrata.anno, 12, 31)
        punti.append(_PuntoCassa("fine", ultimo_giorno, simulazione["cassa_fine_anno_eur"]))
    minimo = min(punti, key=lambda punto: punto.cassa_eur)
    sotto_pavimento = [punto.turno for punto in punti
                       if punto.cassa_eur < pavimento(cfg, punto.giorno) - TOLLERANZA_CASSA_EUR]
    sotto_meta_fido = [punto.turno for punto in punti
                       if punto.cassa_eur < -cfg.CRISI_ROSSO_FIDO * fido - TOLLERANZA_CASSA_EUR]
    cassa_fine_anno_eur = simulazione.get("cassa_fine_anno_eur", punti[-1].cassa_eur)
    return {"cassa_minima_eur": round(minimo.cassa_eur, 2), "turno_minimo": minimo.turno,
            "sotto_pavimento": bool(sotto_pavimento), "turni_sotto_pavimento": sotto_pavimento,
            "sotto_meta_fido": bool(sotto_meta_fido), "turni_sotto_meta_fido": sotto_meta_fido,
            "cassa_fine_anno_eur": round(cassa_fine_anno_eur, 2), "fido_eur": fido}


# ---------------------------------------------------------------- ciclo chiuso

def _uguali(prima, seconda) -> bool:
    """Due decisioni (o loro parti) sono uguali, coi numeri confrontati entro `TOLLERANZA_DECISIONI`."""
    if isinstance(prima, dict) and isinstance(seconda, dict):
        return set(prima) == set(seconda) and all(_uguali(prima[chiave], seconda[chiave]) for chiave in prima)
    if isinstance(prima, list) and isinstance(seconda, list):
        return len(prima) == len(seconda) and all(_uguali(una, altra) for una, altra in zip(prima, seconda))
    if isinstance(prima, (int, float)) and isinstance(seconda, (int, float)) and not isinstance(prima, bool):
        return abs(prima - seconda) <= TOLLERANZA_DECISIONI
    return prima == seconda


@dataclass
class _SocialeAnno:
    """Sociale versato fin qui nella partita giocata e nel ciclo chiuso, in euro."""
    giocato_eur: float = 0.0
    nuovo_eur: float = 0.0


def _rendi_coerente(obs: dict, tick: int, registrata: Partita, decisioni: dict, cfg: config.Config,
                    scenario: Scenario, sociale: _SocialeAnno) -> None:
    """Riscrive sul posto l'osservazione del turno come l'avrebbe vista chi avesse giocato le `decisioni` del
    ciclo chiuso: cassa e debito simulati, listino e permanenza decisi al turno prima, sociale dell'anno
    corretto per la differenza col giocato, niente membri usciti nello scenario."""
    cer = obs.get("cer") if isinstance(obs.get("cer"), dict) else None
    if cer is None:
        return
    cassa_cent = round(simula(registrata, decisioni, cfg, scenario, fino_a=tick)["cassa_eur"][-1] * 100)
    cer["cash_cents"], cer["debt_cents"] = cassa_cent, max(0, -cassa_cent)
    if tick - 1 in decisioni:
        decisione_prima = decisioni[tick - 1]
        cer["listino"], cer["permanenza"] = decisione_prima["listino"], decisione_prima["permanenza"]
        sociale.giocato_eur += _sociale_deciso(registrata.decisioni_giocate.get(tick - 1))
        sociale.nuovo_eur += _numero_finito(decisione_prima.get("sociale_eur"))
        da_inizio_anno = cer.get("year_to_date")
        if isinstance(da_inizio_anno, dict) and "sociale" in da_inizio_anno:
            da_inizio_anno["sociale"] = round(
                _numero_finito(da_inizio_anno["sociale"]) + sociale.nuovo_eur - sociale.giocato_eur, 2)
    usciti = {id_membro for id_membro, tick_uscita in scenario.uscite.items() if tick >= tick_uscita}
    if usciti and isinstance(cer.get("members"), list):
        cer["members"] = [membro for membro in cer["members"]
                          if not (isinstance(membro, dict) and membro.get("id") in usciti)]


def _gemini_interpellato(diario: dict) -> bool:
    """Nella partita giocata a quel turno si è passati da Gemini (risposta, errore o salto registrati)."""
    return bool(diario.get("gemini") or diario.get("gemini_errore") or diario.get("gemini_saltato"))


def ciclo_chiuso(cartella, cfg: config.Config | None = None, scenario: Scenario | None = None,
                 parametri_diario: bool = True, ctx_fn=None) -> dict:
    """Rigioca la partita con `cfg`: a ogni turno l'osservazione riceve cassa e debito simulati, listino e
    permanenza decisi al turno prima, sociale dell'anno coerente, niente membri usciti nello scenario; poi
    contesto.prepara → strategia.decide → parametri Gemini del diario (come replay_fedele) → sicurezza.valida.

    Ritorna la `simulazione` finale con le decisioni nuove, i suoi `indicatori`, le `decisioni` per tick,
    quante sono `uguali_alle_giocate`, i `turni`, il tempo della decisione più lenta (`tempo_max_s`) e il
    nome dello `scenario`. `ctx_fn(obs, match_start, cfg)` sostituisce `contesto.prepara` se è dato."""
    from cer import contesto
    from cer import sicurezza
    from cer import strategia
    registrata = partita(cartella)
    cfg = cfg or config.C
    scenario = scenario or Scenario()
    strategia.memoria.clear()
    contesto.azzera()
    decisioni, par = {}, None
    sociale = _SocialeAnno()
    uguali_alle_giocate, tempi_s = 0, []
    for tick in registrata.ticks:
        obs = registrata.osservazione(tick)
        _rendi_coerente(obs, tick, registrata, decisioni, cfg, scenario, sociale)
        inizio_s = time.time()
        if ctx_fn:
            ctx = ctx_fn(obs, registrata.match_start, cfg)
        else:
            ctx = contesto.prepara(obs, registrata.match_start, cfg)
        decisione = strategia.decide(obs, None, ctx)
        diario = registrata.diari.get(tick, {})
        if parametri_diario:
            # i parametri di Gemini restano quelli dell'ultima risposta registrata, come nella partita giocata
            if isinstance(diario.get("gemini"), dict):
                par = diario["gemini"]
            if par is not None and _gemini_interpellato(diario):
                decisione = strategia.applica_proposta(decisione, par)
        decisione = sicurezza.valida(decisione, obs, [], ctx)
        tempi_s.append(time.time() - inizio_s)
        if hasattr(contesto, "dopo_decisione"):
            contesto.dopo_decisione(obs, decisione, ctx)
        decisioni[tick] = decisione
        if tick in registrata.decisioni_giocate and _uguali(registrata.decisioni_giocate[tick], decisione):
            uguali_alle_giocate += 1
        del obs
    simulazione = simula(registrata, decisioni, cfg, scenario)
    return {"simulazione": simulazione, "indicatori": indicatori(registrata, simulazione, cfg),
            "decisioni": decisioni,
            "uguali_alle_giocate": uguali_alle_giocate, "turni": len(registrata.ticks),
            "tempo_max_s": max(tempi_s or [0.0]), "scenario": scenario.nome}


def _stampa_riassunto(cartella: str) -> None:
    """Riga di comando: ricostruzione, premi veri contro modello, indicatori e saldi stimati di una partita."""
    ricostruzione = ricostruisci(cartella)
    print(f"ricostruzione: {ricostruzione['turni']} turni, "
          f"differenza massima {ricostruzione['max_differenza_cent']} centesimi")
    premi = premi_modello(cartella)
    for mese in sorted(premi["veri"]):
        veri, stima = premi["veri"][mese], premi["stima"].get(mese, 0.0)
        errore_percento = 100 * (stima - veri) / veri if veri else 0
        print(f"  mese {mese + 1:2d}: premi veri {veri:10.2f}  modello {stima:10.2f}  ({errore_percento:+.2f}%)")
    simulazione = simula(cartella, None, config.Config())
    print(json.dumps(indicatori(cartella, simulazione, config.Config()), indent=1))
    print(json.dumps(simulazione["saldi_stimati"], indent=1))


if __name__ == "__main__":
    import sys
    _stampa_riassunto(sys.argv[1] if len(sys.argv) > 1 else str(REGISTRAZIONI / "m261219-89cb5b"))
