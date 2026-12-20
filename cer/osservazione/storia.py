"""Pacchetto E: storia del match, registro delle persone, apertura e fase, segnali S1-S5, piano B e avversari.

Cosa scrive in ctx (solo con USA_STORIA; lo chiama contesto.prepara prima di strategia.decide):
  storia     Storia: .turni (un record compatto per turno, vedi _aggiungi_turno), .registro, .apertura
  registro   dict id -> {"tipo", "categoria", "kwp", "consumo_kwh", "cer", "libero_dal", "visto_tick",
             "primo_tick", "offerte": [{"tick", "bonus", "esito": "accettata"|"rifiutata"|"in_corso"}], "nostro"}
  apertura   {"aperto", "data" (fine del vincolo iniziale, ISO), "turno_apertura", "data_apertura"}
  fase       "preparazione" | "presa" | "tenuta" | "marketing" | "finale"
  segnali    {"S1".."S5": {"valore", "allarme", "attivo", ...}, "piano_b": [azioni], "avversari": {...}}
             allarme = condizione del turno; attivo = allarme anche al turno prima (filtro dal rumore).
             Il piano B si accende solo su segnali attivi e solo a mercato aperto.

Persistenza: <cartella base>/<match_id>/storia.json, scrittura atomica (tmp + os.replace). La cartella base è
ctx["stato"]["E_cartella"] se c'è, altrimenti CARTELLA_BASE (registrazioni/ accanto al codice, dove agente.py
salva tick e decisioni). Senza cartella esplicita non si scrive se decisione_<tick>.json esiste già: vuol dire
che si sta rigiocando una partita registrata (prova_locale) e le registrazioni non vanno toccate.
Se il processo riparte a metà partita la storia si ricarica da storia.json e i turni mancanti si rigiocano
dai file tick_XXX/decisione_XXX (ricostruisci).

Le fasi si ricavano dai dati (date del calendario, since/libero_dal), mai dal numero del turno.
Nessun testo libero (nota, avvisi, motivo) viene letto o copiato. Nessuna funzione pubblica solleva eccezioni.

Come leggere il file, dall'alto in basso: costanti; piccoli strumenti (pulizia di listini e numeri, valore di un
listino per un tipo di membro); la classe Storia; il turno che entra nella storia (_aggiungi_turno e i suoi
passi, poi la fase); la decisione annotata nel turno (_annota_decisione); i segnali; la persistenza;
l'interfaccia chiamata da contesto.
"""
from __future__ import annotations

import json
import logging
import math
import os
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from cer import config
from cer.comuni import CATEGORIE, FASCE, come_dict, come_lista, data, numero
from cer.percorsi import REGISTRAZIONI

log = logging.getLogger("storia")

CARTELLA_BASE = REGISTRAZIONI
NOME_FILE = "storia.json"
VERSIONE = 1                  # versione del formato di storia.json: un file di un'altra versione non si rilegge

CANALI = ("immissione", "prelievo")                  # i due lati di un listino
ESITI_RISOLTI = ("accettata", "rifiutata")           # esiti definitivi di un'offerta
ESITI_OFFERTA = ("accettata", "rifiutata", "in_corso")
ORE_GIORNO = 24
MESI_ANNO = 12

# Profili di riferimento per confrontare listini (quota dei kWh per fascia 0-4 ... 20-24). Sono forme, non
# misure di uno scenario: consumo di un'azienda (lo stesso profilo di riserva di mercato.PROFILO_CONSUMO)
# e immissione solare.
PROFILO_CONSUMO = (0.12, 0.13, 0.19, 0.19, 0.18, 0.19)
PROFILO_SOLARE = (0.0, 0.05, 0.40, 0.42, 0.13, 0.0)
TIPO_AZIENDA_DI_RIFERIMENTO = "pmi_consumatrice"     # l'azienda tipo con cui S3 confronta i listini
MESE_PRIMAVERA = 3            # da marzo (primavera meteorologica) la cassa positiva apre il marketing
TURNI_FINALI_MIN = 2          # la fase finale dura almeno due turni

# Soglie dei segnali (sezione 6 del piano).
S1_MIN_OFFERTE = 8            # S1: offerte ad aziende risolte che servono perché possa scattare l'allarme
S1_SOGLIA = 0.30              # S1: allarme sotto questa quota di offerte accettate
S2_SOGLIA = 0.20              # S2: allarme sotto questa quota di aziende nostre fra quelle viste
S2_TURNI_DOPO_APERTURA = 3    # S2: nessun allarme prima di tanti turni dall'apertura del mercato
S3_SOGLIA = 1.0               # S3: allarme se il nostro listino vale meno del miglior concorrente (rapporto < 1)
S3_RAPPORTO_MAX = 10.0        # S3: tetto al rapporto nostro / migliore (anche quando il migliore è a zero)
S5_MIN_OFFERTE = 8            # S5: offerte risolte con una previsione che servono per misurare l'errore
S5_SOGLIA = 0.20              # S5: allarme oltre questo scarto medio per offerta fra accettazioni previste e vere
S5_RIFERIMENTO = 0.5          # S5: senza previsioni, quota di accettazioni con cui ci si confronta
DIFFICOLTA_FIDUCIA = 0.35     # una CER è "in difficoltà" con la fiducia sotto questa soglia...
DIFFICOLTA_TAGLIO = 0.25      # ...o se ha tagliato il listino di una categoria di oltre questa quota
LIVELLO_MIN = 0.05            # sotto questa somma di prezzi un listino è "a zero": un taglio da lì non conta
VALORE_TRASCURABILE_EUR_KWH = 1e-9   # un listino che vale meno di così è a zero: non ci si divide
VANTAGGIO_MAX = 99.0          # tetto al rapporto fra il nostro listino e quello della CER d'origine

# Tetti di plausibilità con cui comuni.numero pulisce i numeri dell'osservazione. Restano scritti com'erano,
# interi o float: un valore tagliato al limite ne prende il tipo e così finisce nel json della storia.
TICK_MAX = 1e6
N_TICKS_MAX = 1e5
GIORNI_TURNO_MAX = 366
LISTINO_MAX_ASSOLUTO_EUR_KWH = 10.0   # nessun prezzo di listino (né il limite della regia) è credibile oltre
LISTINO_MAX_DEFAULT_EUR_KWH = 1.0     # se il limite non arriva né dall'osservazione né da match_start
PERMANENZA_MAX_EUR_MESE = 1e4
BONUS_MAX_EUR = 1e6
KWP_MAX = 1e5
CONSUMO_ANNUO_MAX_KWH = 1e8
MEMBRI_MAX = 1e6
CASSA_MAX_CENTS = 1e12
IMPORTO_MAX_EUR = 1e9                 # incentivo maturato, sociale versato o deciso
CONDIVISA_DA_INIZIO_ANNO_MAX_KWH = 1e10
CONTATTI_MAX = 1e6
PUNTATA_MAX_EUR = 1e4
INDICE_SOLARE_MAX = 2
FIDUCIA_DEFAULT = 0.5

ERRORE_MAX_CARATTERI = 200    # lunghezza massima di un errore annotato in ctx["errori"]


# ------------------------------------------------------------------ piccoli strumenti


def _iso(giorno: date | None) -> str | None:
    """Data in formato ISO (AAAA-MM-GG), None se manca."""
    return giorno.isoformat() if giorno else None


def _tick(obs: dict, default: int = -1) -> int:
    """Numero del turno dell'osservazione; default se manca o non è un numero."""
    return int(numero(come_dict(obs).get("tick"), -1, TICK_MAX, default))


def _mediana(valori: list) -> float | None:
    """Mediana dei soli numeri finiti (None, testo e NaN si scartano); None se non ne resta nessuno."""
    numeri = sorted(valore for valore in valori if isinstance(valore, (int, float)) and math.isfinite(valore))
    if not numeri:
        return None
    centro = len(numeri) // 2
    if len(numeri) % 2:
        return numeri[centro]
    return (numeri[centro - 1] + numeri[centro]) / 2


def _azienda(tipo) -> bool:
    """Industrie e PMI (non i produttori), riconosciute dal nome del tipo."""
    nome_tipo = str(tipo or "")
    return "industria" in nome_tipo or nome_tipo.startswith("pmi")


def _categoria_tipo(tipo, registro: dict | None = None) -> str:
    """Categoria ("non_impresa" o "impresa") di un tipo di membro di cui non si conosce quella dichiarata.

    Famiglie e aziende si riconoscono dal nome. Per gli altri tipi (i produttori) vale la categoria più
    frequente fra le persone di quel tipo già viste nel registro; senza registro, o a parità, "impresa"."""
    nome_tipo = str(tipo or "")
    if nome_tipo.startswith("famiglia"):
        return "non_impresa"
    if _azienda(nome_tipo):
        return "impresa"
    if registro:
        viste_per_categoria = {categoria: 0 for categoria in CATEGORIE}
        for persona in registro.values():
            if persona.get("tipo") == nome_tipo and persona.get("categoria") in viste_per_categoria:
                viste_per_categoria[persona["categoria"]] += 1
        if viste_per_categoria["non_impresa"] > viste_per_categoria["impresa"]:
            return "non_impresa"
    return "impresa"


def _prezzi_puliti(prezzi, prezzo_max: float) -> list[float]:
    """Esattamente FASCE prezzi in €/kWh fra 0 e prezzo_max, arrotondati; le fasce che mancano valgono 0."""
    una_voce_per_fascia = (come_lista(prezzi) + [0] * FASCE)[:FASCE]
    return [round(numero(prezzo, 0.0, prezzo_max), 5) for prezzo in una_voce_per_fascia]


def _listino_pulito(listino, prezzo_max: float) -> dict:
    """Listino in forma fissa: categoria -> {"immissione": [€/kWh per fascia], "prelievo": [...]}."""
    pulito = {}
    for categoria in CATEGORIE:
        prezzi_categoria = come_dict(come_dict(listino).get(categoria))
        pulito[categoria] = {canale: _prezzi_puliti(prezzi_categoria.get(canale), prezzo_max) for canale in CANALI}
    return pulito


def _permanenza_pulita(permanenza) -> dict:
    """Premio di permanenza in forma fissa: categoria -> € al mese."""
    permanenza = come_dict(permanenza)
    return {categoria: round(numero(permanenza.get(f"{categoria}_eur_mese"), 0.0, PERMANENZA_MAX_EUR_MESE), 4)
            for categoria in CATEGORIE}


def _profili_di_riferimento(tipo) -> tuple[tuple, tuple]:
    """(quote di immissione, quote di prelievo) per fascia di un membro di quel tipo: un produttore immette
    soltanto, un prosumer fa metà e metà, tutti gli altri prelevano soltanto."""
    nome_tipo = str(tipo or "")
    nessuna_energia = (0.0,) * FASCE
    if "produttore" in nome_tipo:
        return PROFILO_SOLARE, nessuna_energia
    if "prosumer" in nome_tipo:
        return tuple(quota / 2 for quota in PROFILO_SOLARE), tuple(quota / 2 for quota in PROFILO_CONSUMO)
    return nessuna_energia, PROFILO_CONSUMO


def _prezzo_di_fascia(prezzi: list, fascia: int) -> float:
    """Prezzo della fascia, 0 se la lista è più corta o il valore non è un numero."""
    return numero(prezzi[fascia] if fascia < len(prezzi) else 0)


def _valore_listino(listino: dict, permanenza: dict | None, tipo, categoria: str,
                    kwh_mese: float | None = None) -> float:
    """€/kWh medi che un listino dà a un membro di quel tipo (profilo di riferimento); con kwh_mese noto la
    permanenza mensile entra come €/kWh in più."""
    quote_immissione, quote_prelievo = _profili_di_riferimento(tipo)
    prezzi_categoria = come_dict(come_dict(listino).get(categoria))
    prezzi_immissione = come_lista(prezzi_categoria.get("immissione"))
    prezzi_prelievo = come_lista(prezzi_categoria.get("prelievo"))
    valore_eur_kwh = sum(
        quote_immissione[fascia] * _prezzo_di_fascia(prezzi_immissione, fascia)
        + quote_prelievo[fascia] * _prezzo_di_fascia(prezzi_prelievo, fascia)
        for fascia in range(FASCE))
    if kwh_mese and kwh_mese > 0 and permanenza:
        valore_eur_kwh += numero(come_dict(permanenza).get(categoria)) / kwh_mese
    return valore_eur_kwh


def _livello_listino(listino: dict, categoria: str) -> float:
    """Somma di tutti i prezzi della categoria (immissione e prelievo): dice quanto è "alto" un listino."""
    prezzi_categoria = come_dict(come_dict(listino).get(categoria))
    tutti_i_prezzi = come_lista(prezzi_categoria.get("immissione")) + come_lista(prezzi_categoria.get("prelievo"))
    return sum(numero(prezzo) for prezzo in tutti_i_prezzi)


def _match_start(ctx) -> dict:
    """Il messaggio di inizio partita tenuto nel contesto, {} se manca."""
    return come_dict(come_dict(ctx).get("match_start"))


def _numero_turni(obs: dict, match_start: dict) -> int | None:
    """Turni totali della partita, dall'osservazione o altrimenti da match_start; None se non si sa."""
    turni = (numero(come_dict(obs).get("n_ticks"), 0, N_TICKS_MAX, 0)
             or numero(match_start.get("n_ticks"), 0, N_TICKS_MAX, 0))
    return int(turni) if turni >= 1 else None


def _turni_finali(turni_totali: int, cfg: config.Config) -> int:
    """Quanti turni dura la fase finale: TURNI_FINALI_FRAZIONE della partita, almeno TURNI_FINALI_MIN."""
    return max(TURNI_FINALI_MIN, int(round(cfg.TURNI_FINALI_FRAZIONE * turni_totali)))


def _data_piu_frequente(date_viste: list[date]) -> date:
    """La data che compare più volte; a parità, la più vecchia."""
    return max(set(date_viste), key=lambda giorno: (date_viste.count(giorno), -giorno.toordinal()))


def _data_vincolo(obs: dict, match_start: dict, cfg: config.Config) -> date | None:
    """Fine del vincolo iniziale: libero_dal dei membri se il server lo manda (il più frequente), altrimenti
    la data di fondazione (since più vecchio dei membri, o inizio del calendario) più VINCOLO_GIORNI."""
    membri = [membro for membro in come_lista(come_dict(come_dict(obs).get("cer")).get("members"))
              if isinstance(membro, dict)]
    date_libero_dal = [giorno for giorno in (data(membro.get("libero_dal")) for membro in membri) if giorno]
    if date_libero_dal:
        return _data_piu_frequente(date_libero_dal)
    date_ingresso = [giorno for giorno in (data(membro.get("since")) for membro in membri) if giorno]
    fondazione = min(date_ingresso) if date_ingresso else None
    if fondazione is None:
        calendario = [periodo for periodo in come_lista(match_start.get("calendar")) if isinstance(periodo, dict)]
        fondazione = data(calendario[0].get("from")) if calendario else None
    return fondazione + timedelta(days=cfg.VINCOLO_GIORNI) if fondazione else None


def _ci_sono_candidati_di_altre_cer(obs: dict) -> bool:
    """Vero se fra i candidati del mercato c'è almeno un membro di un'altra CER: il mercato è aperto."""
    nostro_id = come_dict(come_dict(obs).get("cer")).get("id")
    for candidato in come_lista(come_dict(come_dict(obs).get("market")).get("candidates")):
        cer_attuale = come_dict(candidato).get("cer_attuale")
        if isinstance(cer_attuale, str) and cer_attuale and cer_attuale != nostro_id:
            return True
    return False


# ------------------------------------------------------------------ la storia

class Storia:
    """Storia del match: un record per turno (vedi _aggiungi_turno), registro delle persone, apertura.

    turni          record dei turni in ordine di tick
    registro       id della persona -> scheda (vedi _persona)
    apertura       {"aperto", "data", "turno_apertura", "data_apertura"}
    marketing_dal  turno in cui è cominciata la fase di marketing, None finché non comincia
    """

    def __init__(self, match_id=None):
        self.match_id = match_id
        self.turni: list[dict] = []
        self.registro: dict[str, dict] = {}
        self.apertura: dict = {"aperto": False, "data": None, "turno_apertura": None, "data_apertura": None}
        self.marketing_dal: int | None = None

    def ultimo(self) -> dict | None:
        """Record dell'ultimo turno, None se la storia è vuota."""
        return self.turni[-1] if self.turni else None

    def turno(self, tick: int) -> dict | None:
        """Record del turno con quel numero, None se non c'è."""
        for record in reversed(self.turni):
            if record.get("tick") == tick:
                return record
        return None

    def to_dict(self) -> dict:
        """Contenuto di storia.json (gli oggetti sono quelli vivi, non copie)."""
        return {"versione": VERSIONE, "match_id": self.match_id, "turni": self.turni, "registro": self.registro,
                "apertura": self.apertura, "marketing_dal": self.marketing_dal}

    @classmethod
    def da_dict(cls, salvata: dict) -> "Storia":
        """Storia riletta da storia.json: si tengono solo i turni e le schede ben formati."""
        storia = cls(salvata.get("match_id"))
        storia.turni = [record for record in come_lista(salvata.get("turni"))
                        if isinstance(record, dict) and isinstance(record.get("tick"), int)]
        storia.registro = {id_persona: persona for id_persona, persona in come_dict(salvata.get("registro")).items()
                           if isinstance(persona, dict)}
        storia.apertura.update(come_dict(salvata.get("apertura")))
        marketing_dal = salvata.get("marketing_dal")
        storia.marketing_dal = marketing_dal if isinstance(marketing_dal, int) else None
        return storia


def _persona(registro: dict, id_persona: str, tick: int) -> dict:
    """Scheda della persona nel registro; se è la prima volta che la si vede viene creata vuota."""
    persona = registro.get(id_persona)
    if persona is None:
        persona = registro[id_persona] = {
            "tipo": None, "categoria": None, "kwp": 0.0, "consumo_kwh": 0.0, "cer": None, "libero_dal": None,
            "visto_tick": tick, "primo_tick": tick, "offerte": [], "nostro": False}
    return persona


# ------------------------------------------------------------------ il turno che entra nella storia

def _aggiungi_turno(storia: Storia, obs: dict, match_start: dict, cfg: config.Config) -> dict:
    """Aggiunge il turno di obs alla storia e al registro e ritorna il suo record. Deterministica: la usano
    sia il turno dal vivo sia ricostruisci, così la storia ricostruita è identica.

    Il record (una voce di storia.turni, salvata in storia.json) ha, in quest'ordine:
      tick, da, a    numero del turno e date ISO di inizio e fine
      nostro_id      id della nostra CER
      noi            {cassa, debito (€), membri, per_tipo, incentivo_ytd (€), condivisa_ytd (kWh), sociale_ytd (€)}
      esiti          del turno chiuso: {entrati: [{id, da, bonus}], usciti: [{id, verso}], offerte: [{id, esito}]}
      cer            id -> {listino, perm, membri, fiducia, reputazione}: fotografia di ogni CER, anche la nostra
      candidati      {n, con_cer, per_tipo}
      meteo          {sole, n_eventi}
      decisione      {offerte, listino, permanenza, sociale, campagne, bonus_totale}: la aggiunge
                     _annota_decisione dopo l'invio (qui c'è solo se il turno viene ripassato)
      fase, segnali  fase del turno e segnali grezzi S1-S5
    """
    obs = come_dict(obs)
    cer = come_dict(obs.get("cer"))
    mercato = come_dict(obs.get("market"))
    listino_max = _listino_max(obs, match_start)
    tick = _tick(obs)
    if tick < 0:
        tick = (storia.turni[-1]["tick"] + 1) if storia.turni else 0
    inizio = data(obs.get("tick_start"))
    nostro_id = cer.get("id") if isinstance(cer.get("id"), str) else match_start.get("cer_id")
    registro = storia.registro

    decisione_gia_registrata = _togli_turni_da(storia, tick)
    precedente = storia.ultimo()

    # 1. esiti delle offerte del turno prima
    ultimo_turno = come_dict(cer.get("last_tick"))
    esiti = _esiti_offerte(ultimo_turno)
    if precedente is not None:
        _segna_esiti(precedente, registro, esiti)

    # 2. entrati e usciti (mai il motivo); la data del cambio è l'inizio del turno prima (di questo, se manca)
    data_cambio = (data(precedente.get("da")) if precedente else None) or inizio
    entrati = _entrati(ultimo_turno)
    usciti = _registra_usciti(ultimo_turno, registro, tick, data_cambio, cfg)

    # 3-6. candidati, nostri membri, fotografia delle CER (anche la nostra), apertura del mercato
    candidati = _registra_candidati(mercato, registro, tick, nostro_id)
    presenti, membri_per_tipo = _registra_membri(cer, registro, tick, nostro_id, cfg)
    fotografie = _fotografa_cer(mercato, cer, nostro_id, len(presenti), listino_max)
    _aggiorna_apertura(storia.apertura, obs, match_start, cfg, tick, inizio)

    esiti_ordinati = [{"id": id_persona, "esito": esito} for id_persona, esito in sorted(esiti.items())]
    record = {
        "tick": tick, "da": _iso(inizio), "a": _iso(data(obs.get("tick_end"))), "nostro_id": nostro_id,
        "noi": _nostri_conti(cer, len(presenti), membri_per_tipo),
        "esiti": {"entrati": entrati, "usciti": usciti, "offerte": esiti_ordinati},
        "cer": fotografie,
        "candidati": candidati,
        "meteo": _meteo_previsto(come_dict(obs.get("forecast"))),
    }
    if decisione_gia_registrata is not None:
        record["decisione"] = decisione_gia_registrata
    record["fase"] = _fase(storia, record, obs, match_start, cfg)
    storia.turni.append(record)
    record["segnali"] = _segnali_turno(storia, record)
    return record


def _listino_max(obs: dict, match_start: dict) -> float:
    """Prezzo massimo di listino ammesso (€/kWh): dai limiti dell'osservazione, altrimenti di match_start."""
    return (numero(come_dict(obs.get("limits")).get("listino_max_eur_kwh"), 0.0, LISTINO_MAX_ASSOLUTO_EUR_KWH, 0.0)
            or numero(come_dict(match_start.get("limits")).get("listino_max_eur_kwh"),
                      0.0, LISTINO_MAX_ASSOLUTO_EUR_KWH, 0.0)
            or LISTINO_MAX_DEFAULT_EUR_KWH)


def _togli_turni_da(storia: Storia, tick: int) -> dict | None:
    """Toglie dalla storia i record dal turno `tick` in poi e ritorna la decisione che era già registrata per
    quel turno. Serve quando lo stesso turno viene ripassato (riavvio, doppia chiamata): si rifà il record
    tenendo la decisione."""
    decisione_gia_registrata = None
    while storia.turni and storia.turni[-1]["tick"] >= tick:
        tolto = storia.turni.pop()
        if tolto["tick"] == tick:
            decisione_gia_registrata = tolto.get("decisione")
    return decisione_gia_registrata


def _esiti_offerte(ultimo_turno: dict) -> dict:
    """id del candidato -> esito ("accettata", "rifiutata", "in_corso") delle offerte del turno chiuso."""
    esiti = {}
    for offerta in come_lista(ultimo_turno.get("offerte")):
        offerta = come_dict(offerta)
        id_persona, esito = offerta.get("candidate_id"), offerta.get("esito")
        if isinstance(id_persona, str) and esito in ESITI_OFFERTA:
            esiti[id_persona] = esito
    return esiti


def _segna_esiti(precedente: dict, registro: dict, esiti: dict) -> None:
    """Scrive gli esiti arrivati ora sulle offerte fatte al turno prima: nella decisione di quel record e
    nelle schede delle persone."""
    for offerta in come_lista(come_dict(precedente.get("decisione")).get("offerte")):
        if offerta.get("id") in esiti:
            offerta["esito"] = esiti[offerta["id"]]
    for id_persona, esito in esiti.items():
        for offerta in come_lista(come_dict(registro.get(id_persona)).get("offerte")):
            if offerta.get("tick") == precedente["tick"]:
                offerta["esito"] = esito


def _entrati(ultimo_turno: dict) -> list[dict]:
    """Chi è entrato nella nostra CER nel turno chiuso: [{id, da (CER di provenienza), bonus (€)}]."""
    entrati = []
    for entrato in come_lista(ultimo_turno.get("entrati")):
        entrato = come_dict(entrato)
        if isinstance(entrato.get("id"), str):
            cer_di_provenienza = entrato.get("da") if isinstance(entrato.get("da"), str) else None
            bonus_eur = round(numero(entrato.get("bonus_eur"), 0, BONUS_MAX_EUR), 2)
            entrati.append({"id": entrato["id"], "da": cer_di_provenienza, "bonus": bonus_eur})
    return entrati


def _registra_usciti(ultimo_turno: dict, registro: dict, tick: int, data_cambio: date | None,
                     cfg: config.Config) -> list[dict]:
    """Chi è uscito dalla nostra CER nel turno chiuso: [{id, verso (CER di arrivo)}]. Nel registro non è più
    nostro e, se la data del cambio è nota, il suo libero_dal diventa quella data più VINCOLO_GIORNI."""
    usciti = []
    for uscito in come_lista(ultimo_turno.get("usciti")):
        uscito = come_dict(uscito)
        if isinstance(uscito.get("id"), str):
            cer_di_arrivo = uscito.get("verso") if isinstance(uscito.get("verso"), str) else None
            usciti.append({"id": uscito["id"], "verso": cer_di_arrivo})
            persona = _persona(registro, uscito["id"], tick)
            persona["nostro"], persona["cer"] = False, cer_di_arrivo
            if data_cambio:
                persona["libero_dal"] = _iso(data_cambio + timedelta(days=cfg.VINCOLO_GIORNI))
    return usciti


def _tipo_dichiarato(scheda: dict, persona: dict):
    """Tipo scritto nella scheda dell'osservazione (candidato o membro); se manca resta quello già noto."""
    return scheda.get("type") if isinstance(scheda.get("type"), str) else persona.get("tipo")


def _categoria_dichiarata(scheda: dict, persona: dict):
    """Categoria scritta nella scheda dell'osservazione; se non è valida resta quella già nota."""
    return scheda.get("category") if scheda.get("category") in CATEGORIE else persona.get("categoria")


def _kwp_dichiarati(scheda: dict, persona: dict) -> float:
    """kWp scritti nella scheda dell'osservazione; se non sono un numero restano quelli già noti."""
    return round(numero(scheda.get("kwp"), 0, KWP_MAX, persona.get("kwp") or 0.0), 3)


def _registra_candidati(mercato: dict, registro: dict, tick: int, nostro_id) -> dict:
    """Aggiorna le schede dei candidati del mercato e ritorna il conto del turno:
    {"n": candidati, "con_cer": quanti sono già in una CER, "per_tipo": tipo -> quanti}."""
    quanti, con_cer, per_tipo = 0, 0, {}
    for candidato in come_lista(mercato.get("candidates")):
        candidato = come_dict(candidato)
        id_persona = candidato.get("id")
        if not isinstance(id_persona, str):
            continue
        quanti += 1
        persona = _persona(registro, id_persona, tick)
        tipo = _tipo_dichiarato(candidato, persona)
        per_tipo[str(tipo)] = per_tipo.get(str(tipo), 0) + 1
        cer_attuale = candidato.get("cer_attuale")
        if not (isinstance(cer_attuale, str) and cer_attuale):
            cer_attuale = None
        if cer_attuale is not None:
            con_cer += 1
        consumo_kwh = round(numero(candidato.get("consumo_annuo_stimato_kwh"), 0, CONSUMO_ANNUO_MAX_KWH,
                                   persona.get("consumo_kwh") or 0.0), 1)
        persona.update({
            "tipo": tipo,
            "categoria": _categoria_dichiarata(candidato, persona),
            "kwp": _kwp_dichiarati(candidato, persona),
            "consumo_kwh": consumo_kwh,
            "cer": cer_attuale, "visto_tick": tick, "nostro": bool(cer_attuale and cer_attuale == nostro_id)})
        libero_dal = data(candidato.get("libero_dal"))
        if libero_dal:
            persona["libero_dal"] = _iso(libero_dal)
    return {"n": quanti, "con_cer": con_cer, "per_tipo": per_tipo}


def _registra_membri(cer: dict, registro: dict, tick: int, nostro_id, cfg: config.Config) -> tuple[set, dict]:
    """Aggiorna le schede dei nostri membri e ritorna (id dei presenti, tipo -> quanti). Il vincolo di un
    membro finisce a libero_dal se il server lo manda, altrimenti VINCOLO_GIORNI dopo il suo ingresso."""
    presenti, per_tipo = set(), {}
    for membro in come_lista(cer.get("members")):
        membro = come_dict(membro)
        id_persona = membro.get("id")
        if not isinstance(id_persona, str):
            continue
        presenti.add(id_persona)
        persona = _persona(registro, id_persona, tick)
        tipo = _tipo_dichiarato(membro, persona)
        per_tipo[str(tipo)] = per_tipo.get(str(tipo), 0) + 1
        persona.update({
            "tipo": tipo,
            "categoria": _categoria_dichiarata(membro, persona),
            "kwp": _kwp_dichiarati(membro, persona),
            "cer": nostro_id, "visto_tick": tick, "nostro": True})
        libero_dal = data(membro.get("libero_dal"))
        membro_dal = data(membro.get("since"))
        if libero_dal:
            persona["libero_dal"] = _iso(libero_dal)
        elif membro_dal:
            persona["libero_dal"] = _iso(membro_dal + timedelta(days=cfg.VINCOLO_GIORNI))
    if presenti:
        _togli_chi_non_e_piu_nostro(registro, presenti, nostro_id)
    return presenti, per_tipo


def _togli_chi_non_e_piu_nostro(registro: dict, presenti: set, nostro_id) -> None:
    """Chi era nostro e non c'è più fra i membri (uscita non riportata) non è più nostro."""
    for id_persona, persona in registro.items():
        if persona.get("nostro") and id_persona not in presenti:
            persona["nostro"] = False
            if persona.get("cer") == nostro_id:
                persona["cer"] = None


def _fotografa_cer(mercato: dict, cer: dict, nostro_id, nostri_membri: int, listino_max: float) -> dict:
    """id della CER -> {listino, perm, membri, fiducia, reputazione} per ogni CER del mercato. Se la nostra
    non è nell'elenco la si aggiunge dal nostro stato (senza fiducia e reputazione, che lì non ci sono)."""
    fotografie = {}
    for scheda in come_lista(mercato.get("cers")):
        scheda = come_dict(scheda)
        if isinstance(scheda.get("id"), str):
            fotografie[scheda["id"]] = {
                "listino": _listino_pulito(scheda.get("listino"), listino_max),
                "perm": _permanenza_pulita(scheda.get("permanenza")),
                "membri": int(numero(scheda.get("members"), 0, MEMBRI_MAX)),
                "fiducia": round(numero(scheda.get("fiducia"), 0, 1, FIDUCIA_DEFAULT), 4),
                "reputazione": round(numero(scheda.get("reputazione_sociale"), 0, 1), 4)}
    if nostro_id and nostro_id not in fotografie and isinstance(cer.get("listino"), dict):
        fotografie[nostro_id] = {
            "listino": _listino_pulito(cer.get("listino"), listino_max),
            "perm": _permanenza_pulita(cer.get("permanenza")),
            "membri": nostri_membri, "fiducia": None, "reputazione": None}
    return fotografie


def _aggiorna_apertura(apertura: dict, obs: dict, match_start: dict, cfg: config.Config, tick: int,
                       inizio: date | None) -> None:
    """Fissa la data di fine del vincolo iniziale (una volta sola) e segna il mercato aperto quando compaiono
    candidati di altre CER o quando il turno comincia da quella data in poi."""
    if not apertura.get("data"):
        apertura["data"] = _iso(_data_vincolo(obs, match_start, cfg))
    if not apertura.get("aperto"):
        fine_vincolo = data(apertura.get("data"))
        if _ci_sono_candidati_di_altre_cer(obs) or (inizio and fine_vincolo and inizio >= fine_vincolo):
            apertura.update(aperto=True, turno_apertura=tick, data_apertura=_iso(inizio))


def _nostri_conti(cer: dict, membri: int, membri_per_tipo: dict) -> dict:
    """La voce "noi" del record: cassa e debito in €, membri, e i totali da inizio anno."""
    da_inizio_anno = come_dict(cer.get("year_to_date"))
    return {
        "cassa": round(numero(cer.get("cash_cents"), -CASSA_MAX_CENTS, CASSA_MAX_CENTS) / 100, 2),
        "debito": round(numero(cer.get("debt_cents"), 0, CASSA_MAX_CENTS) / 100, 2),
        "membri": membri, "per_tipo": membri_per_tipo,
        "incentivo_ytd": round(numero(da_inizio_anno.get("incentivo_maturato"), 0, IMPORTO_MAX_EUR), 2),
        "condivisa_ytd": round(numero(da_inizio_anno.get("energia_condivisa_kwh"),
                                      0, CONDIVISA_DA_INIZIO_ANNO_MAX_KWH), 1),
        "sociale_ytd": round(numero(da_inizio_anno.get("sociale"), 0, IMPORTO_MAX_EUR), 2)}


def _meteo_previsto(previsione: dict) -> dict:
    """La voce "meteo" del record: somma dell'indice solare previsto (le prime 24 ore di ogni giorno) e
    numero di eventi annunciati."""
    indici_orari = []
    for giorno in come_lista(previsione.get("indice_solare")):
        indici_orari.extend(come_lista(giorno)[:ORE_GIORNO])
    sole = sum(numero(indice, 0, INDICE_SOLARE_MAX) for indice in indici_orari)
    return {"sole": round(sole, 2), "n_eventi": len(come_lista(previsione.get("eventi")))}


def _fase(storia: Storia, record: dict, obs: dict, match_start: dict, cfg: config.Config) -> str:
    """Fase del turno: "finale" negli ultimi turni, "preparazione" a mercato chiuso, "presa" nei VINCOLO_GIORNI
    dopo l'apertura, poi "tenuta" e, dalla prima volta che la cassa al netto del debito è positiva da marzo in
    poi, "marketing"."""
    tick, inizio = record["tick"], data(record.get("da"))
    turni_totali = _numero_turni(obs, match_start)
    if turni_totali and tick >= turni_totali - _turni_finali(turni_totali, cfg):
        return "finale"
    apertura = storia.apertura
    if not apertura.get("aperto"):
        return "preparazione"
    if _in_presa(apertura, tick, inizio, match_start, cfg):
        return "presa"
    if storia.marketing_dal is not None and storia.marketing_dal <= tick:
        return "marketing"
    cassa_netta = record["noi"]["cassa"] - record["noi"]["debito"]
    if cassa_netta > 0 and inizio and inizio.month >= MESE_PRIMAVERA:
        storia.marketing_dal = tick
        return "marketing"
    return "tenuta"


def _in_presa(apertura: dict, tick: int, inizio: date | None, match_start: dict, cfg: config.Config) -> bool:
    """Vero finché dall'apertura del mercato non sono passati VINCOLO_GIORNI."""
    data_apertura = data(apertura.get("data_apertura"))
    if data_apertura and inizio:
        return inizio < data_apertura + timedelta(days=cfg.VINCOLO_GIORNI)
    # date mancanti: durata del vincolo in turni dal calendario
    giorni_turno = numero(match_start.get("tick_days"), 1, GIORNI_TURNO_MAX, 0)
    if not giorni_turno:
        return False
    turni_dall_apertura = tick - (apertura.get("turno_apertura") or tick)
    return turni_dall_apertura * giorni_turno < cfg.VINCOLO_GIORNI


# ------------------------------------------------------------------ la decisione annotata nel turno

def _annota_decisione(storia: Storia, obs: dict, decisione: dict, previsioni: dict | None = None) -> None:
    """Scrive nel record del turno la decisione inviata, in forma compatta, e segna le offerte nelle schede
    delle persone. previsioni: id del candidato -> probabilità di accettazione (alimenta S5)."""
    obs, decisione = come_dict(obs), come_dict(decisione)
    tick = _tick(obs)
    record = storia.turno(tick) if tick >= 0 else storia.ultimo()
    if record is None:
        return
    listino = _listino_pulito(decisione.get("listino"), LISTINO_MAX_ASSOLUTO_EUR_KWH)
    offerte = []
    for offerta in come_lista(decisione.get("offerte")):
        offerta = come_dict(offerta)
        id_persona = offerta.get("candidate_id")
        if not isinstance(id_persona, str):
            continue
        offerte.append(_annota_offerta(storia.registro, record, listino, id_persona, offerta, previsioni))
    campagne = []
    for campagna in come_lista(decisione.get("campagne")):
        campagna = come_dict(campagna)
        campagne.append({"tipo": campagna.get("tipo") if isinstance(campagna.get("tipo"), str) else None,
                         "contatti": int(numero(campagna.get("contatti"), 0, CONTATTI_MAX)),
                         "puntata_eur": round(numero(campagna.get("puntata_eur"), 0, PUNTATA_MAX_EUR), 2)})
    record["decisione"] = {
        "offerte": offerte, "listino": listino, "permanenza": _permanenza_pulita(decisione.get("permanenza")),
        "sociale": round(numero(decisione.get("sociale_eur"), 0, IMPORTO_MAX_EUR), 2), "campagne": campagne,
        "bonus_totale": round(sum(annotata["bonus"] for annotata in offerte), 2)}


def _annota_offerta(registro: dict, record: dict, listino_nostro: dict, id_persona: str, offerta: dict,
                    previsioni: dict | None) -> dict:
    """Segna l'offerta nella scheda della persona (una sola per turno) e ritorna la voce per la decisione:
    {id, bonus, tipo, cer (d'origine), kwp, consumo_kwh, vantaggio, esito, p (solo se c'è una previsione)}."""
    bonus_eur = round(numero(offerta.get("bonus_eur"), 0, BONUS_MAX_EUR), 2)
    persona = _persona(registro, id_persona, record["tick"])
    persona["offerte"] = [fatta for fatta in persona["offerte"] if fatta.get("tick") != record["tick"]]
    persona["offerte"].append({"tick": record["tick"], "bonus": bonus_eur, "esito": "in_corso"})
    tipo, cer_di_origine = persona.get("tipo"), persona.get("cer")
    if persona.get("categoria") in CATEGORIE:
        categoria = persona.get("categoria")
    else:
        categoria = _categoria_tipo(tipo, registro)
    vantaggio = _vantaggio_di_listino(record, listino_nostro, cer_di_origine, tipo, categoria)
    voce = {"id": id_persona, "bonus": bonus_eur, "tipo": tipo, "cer": cer_di_origine, "kwp": persona.get("kwp"),
            "consumo_kwh": persona.get("consumo_kwh"), "vantaggio": vantaggio, "esito": "in_corso"}
    probabilita = come_dict(previsioni).get(id_persona)
    if isinstance(probabilita, (int, float)) and not isinstance(probabilita, bool) and math.isfinite(probabilita):
        voce["p"] = round(min(max(float(probabilita), 0.0), 1.0), 4)
    return voce


def _vantaggio_di_listino(record: dict, listino_nostro: dict, cer_di_origine, tipo, categoria: str) -> float | None:
    """Quante volte il nostro listino vale quello della CER d'origine per un membro di quel tipo (senza la
    permanenza); None se la CER d'origine non è fra quelle fotografate o se il suo listino è a zero."""
    if not (cer_di_origine and cer_di_origine in record["cer"]):
        return None
    valore_origine = _valore_listino(record["cer"][cer_di_origine]["listino"], None, tipo, categoria)
    if valore_origine > VALORE_TRASCURABILE_EUR_KWH:
        valore_nostro = _valore_listino(listino_nostro, None, tipo, categoria)
        return round(min(VANTAGGIO_MAX, valore_nostro / valore_origine), 3)
    return None


# ------------------------------------------------------------------ segnali

def _consumo_mensile_mediano(persone) -> float | None:
    """kWh al mese: mediana dei consumi annui dichiarati (solo quelli positivi) diviso 12; None se mancano."""
    consumi_annui = [persona.get("consumo_kwh") for persona in persone if (persona.get("consumo_kwh") or 0) > 0]
    mediana_annua = _mediana(consumi_annui)
    return mediana_annua / MESI_ANNO if mediana_annua else None


def _kwh_mese_aziende(registro: dict) -> float | None:
    """Consumo mensile tipico (kWh) di un'azienda fra quelle viste nel registro."""
    return _consumo_mensile_mediano(persona for persona in registro.values() if _azienda(persona.get("tipo")))


@dataclass
class _ConfrontoListini:
    """Quanto vale (€/kWh) il nostro listino per un tipo di membro e quanto il migliore dei concorrenti."""
    nostro: float = 0.0
    migliore: float = 0.0
    miglior_cer: str | None = None


def _confronta_listini(record: dict, tipo, categoria: str, kwh_mese: float | None) -> _ConfrontoListini:
    """Valore del nostro listino e del miglior listino concorrente per un membro di quel tipo, sulle
    fotografie del turno (prezzi col profilo di riferimento, più la permanenza se kwh_mese è noto)."""
    confronto = _ConfrontoListini()
    for id_cer, fotografia in sorted(record["cer"].items()):
        valore_eur_kwh = _valore_listino(fotografia["listino"], fotografia["perm"], tipo, categoria, kwh_mese)
        if id_cer == record.get("nostro_id"):
            confronto.nostro = valore_eur_kwh
        elif valore_eur_kwh > confronto.migliore:
            confronto.migliore, confronto.miglior_cer = valore_eur_kwh, id_cer
    return confronto


def _accettate(offerte: list[dict]) -> int:
    """Quante delle offerte risolte sono state accettate."""
    return sum(1 for offerta in offerte if offerta["esito"] == "accettata")


def _segnali_turno(storia: Storia, record: dict) -> dict:
    """Segnali grezzi del turno (salvati nel record, così il filtro sui 2 turni sopravvive a un riavvio).
    Si calcolano quando il record è già l'ultimo di storia.turni."""
    registro, turni = storia.registro, storia.turni
    return {
        "S1": _segnale_s1(turni),
        "S2": _segnale_s2(registro, storia.apertura, record),
        "S3": _segnale_s3(registro, turni, record),
        "S4": _segnale_s4(registro, record),
        "S5": _segnale_s5(turni),
    }


def _segnale_s1(turni: list[dict]) -> dict:
    """S1: offerte ad aziende accettate su risolte, nelle decisioni dei 2 turni prima."""
    accettate = risolte = 0
    for turno in turni[-3:-1]:
        for offerta in come_lista(come_dict(turno.get("decisione")).get("offerte")):
            if _azienda(offerta.get("tipo")) and offerta.get("esito") in ESITI_RISOLTI:
                risolte += 1
                if offerta["esito"] == "accettata":
                    accettate += 1
    quota_accettate = round(accettate / risolte, 4) if risolte else None
    allarme = bool(risolte >= S1_MIN_OFFERTE and quota_accettate < S1_SOGLIA)
    return {"valore": quota_accettate, "n": risolte, "allarme": allarme}


def _segnale_s2(registro: dict, apertura: dict, record: dict) -> dict:
    """S2: nostre industrie+PMI su tutte quelle viste nel registro."""
    aziende_viste = [persona for persona in registro.values() if _azienda(persona.get("tipo"))]
    nostre = sum(1 for persona in aziende_viste if persona.get("nostro"))
    quota_nostre = round(nostre / len(aziende_viste), 4) if aziende_viste else None
    turno_apertura = apertura.get("turno_apertura")
    allarme = bool(quota_nostre is not None and turno_apertura is not None
                   and record["tick"] - turno_apertura >= S2_TURNI_DOPO_APERTURA and quota_nostre < S2_SOGLIA)
    return {"valore": quota_nostre, "nostre": nostre, "viste": len(aziende_viste), "allarme": allarme}


def _segnale_s3(registro: dict, turni: list[dict], record: dict) -> dict:
    """S3: valore del nostro listino per un'azienda tipo / miglior concorrente (mediana di 2 turni).
    L'azienda tipo preleva con il profilo d'azienda e prende la permanenza."""
    confronto = _confronta_listini(record, TIPO_AZIENDA_DI_RIFERIMENTO, "impresa", _kwh_mese_aziende(registro))
    if confronto.migliore > VALORE_TRASCURABILE_EUR_KWH:
        rapporto = min(S3_RAPPORTO_MAX, confronto.nostro / confronto.migliore)
    else:  # nessun concorrente paga qualcosa: alla pari se anche noi siamo a zero, altrimenti il massimo
        rapporto = 1.0 if confronto.nostro <= VALORE_TRASCURABILE_EUR_KWH else S3_RAPPORTO_MAX
    rapporti = [rapporto]
    if len(turni) >= 2:  # il rapporto del turno prima, se c'è
        rapporti.append(come_dict(come_dict(turni[-2].get("segnali")).get("S3")).get("rapporto"))
    mediana = _mediana(rapporti)
    return {"valore": round(mediana, 4), "rapporto": round(rapporto, 4),
            "nostro_eur_kwh": round(confronto.nostro, 5), "miglior_eur_kwh": round(confronto.migliore, 5),
            "miglior_cer": confronto.miglior_cer, "allarme": bool(mediana < S3_SOGLIA)}


def _segnale_s4(registro: dict, record: dict) -> dict:
    """S4: aziende entrate e uscite nel turno chiuso."""
    def aziende(passaggi: list[dict]) -> int:
        return sum(1 for passaggio in passaggi if _azienda(come_dict(registro.get(passaggio["id"])).get("tipo")))

    entrate = aziende(record["esiti"]["entrati"])
    uscite = aziende(record["esiti"]["usciti"])
    return {"valore": entrate - uscite, "entrate": entrate, "uscite": uscite, "allarme": uscite > entrate}


def _segnale_s5(turni: list[dict]) -> dict:
    """S5: accettazioni previste vs vere sulle offerte risolte ora. Senza previsioni (ctx["previsione_offerte"]
    non fornito) si mostra lo scarto dal riferimento 0,5 ma senza allarme."""
    risolte = []
    if len(turni) >= 2:
        offerte_turno_prima = come_lista(come_dict(turni[-2].get("decisione")).get("offerte"))
        risolte = [offerta for offerta in offerte_turno_prima if offerta.get("esito") in ESITI_RISOLTI]
    con_previsione = [offerta for offerta in risolte if isinstance(offerta.get("p"), (int, float))]
    if len(con_previsione) >= S5_MIN_OFFERTE:
        accettate_vere = _accettate(con_previsione)
        accettate_previste = sum(offerta["p"] for offerta in con_previsione)
        errore = abs(accettate_vere - accettate_previste) / len(con_previsione)
        return {"valore": round(errore, 4), "n": len(con_previsione), "riferimento": "previsioni",
                "allarme": errore > S5_SOGLIA}
    scarto = round(_accettate(risolte) / len(risolte) - S5_RIFERIMENTO, 4) if risolte else None
    return {"valore": scarto, "n": len(risolte), "riferimento": "0,5 senza previsioni", "allarme": False}


def _miglior_valore_per_tipo(record: dict, registro: dict) -> dict:
    """tipo di membro -> {"cer": miglior concorrente, "valore": suo €/kWh, "nostro": nostro €/kWh}, per ogni
    tipo visto nel registro."""
    tipi = sorted({str(persona.get("tipo")) for persona in registro.values() if isinstance(persona.get("tipo"), str)})
    migliori = {}
    for tipo in tipi:
        categoria = _categoria_tipo(tipo, registro)
        kwh_mese = _consumo_mensile_mediano(persona for persona in registro.values() if persona.get("tipo") == tipo)
        if "produttore" in tipo:
            kwh_mese = None  # per i produttori la permanenza non entra nel confronto
        confronto = _confronta_listini(record, tipo, categoria, kwh_mese)
        migliori[tipo] = {"cer": confronto.miglior_cer, "valore": round(confronto.migliore, 5),
                          "nostro": round(confronto.nostro, 5)}
    return migliori


def _conta_passaggi(storia: Storia, elenco: str, campo: str, solo_aziende: bool) -> dict:
    """CER -> quante persone sono passate, su tutta la partita, dalla più frequente. elenco e campo degli
    esiti: "usciti" e "verso" (chi ce le prende), oppure "entrati" e "da" (da chi le prendiamo)."""
    passaggi_per_cer = {}
    for turno in storia.turni:
        for passaggio in turno["esiti"][elenco]:
            altra_cer = passaggio.get(campo)
            if altra_cer and (not solo_aziende
                              or _azienda(come_dict(storia.registro.get(passaggio["id"])).get("tipo"))):
                passaggi_per_cer[altra_cer] = passaggi_per_cer.get(altra_cer, 0) + 1
    return dict(sorted(passaggi_per_cer.items(), key=lambda voce: (-voce[1], voce[0])))


def _classifica_reputazione(record: dict) -> list[list]:
    """[[id della CER, reputazione sociale], ...] dalla più alta, per le CER di cui è nota."""
    note = [(id_cer, fotografia.get("reputazione")) for id_cer, fotografia in record["cer"].items()
            if fotografia.get("reputazione") is not None]
    classifica = sorted(note, key=lambda voce: (-voce[1], voce[0]))
    return [[id_cer, reputazione] for id_cer, reputazione in classifica]


def _cer_in_difficolta(storia: Storia, record: dict) -> tuple[list, dict]:
    """(id delle CER concorrenti in difficoltà, id -> motivi). Motivi: "fiducia" sotto DIFFICOLTA_FIDUCIA,
    "taglio_<categoria>" se il listino della categoria è sceso di oltre DIFFICOLTA_TAGLIO rispetto al più
    alto dei 2 turni prima."""
    in_difficolta, motivi_per_cer = [], {}
    turni_precedenti = list(storia.turni[-3:-1])
    for id_cer, fotografia in sorted(record["cer"].items()):
        if id_cer == record.get("nostro_id"):
            continue
        motivi = []
        if fotografia.get("fiducia") is not None and fotografia["fiducia"] < DIFFICOLTA_FIDUCIA:
            motivi.append("fiducia")
        for categoria in CATEGORIE:
            livelli_prima = [_livello_listino(turno["cer"][id_cer]["listino"], categoria)
                             for turno in turni_precedenti if id_cer in turno["cer"]]
            if (livelli_prima and max(livelli_prima) > LIVELLO_MIN
                    and _livello_listino(fotografia["listino"], categoria)
                    < (1 - DIFFICOLTA_TAGLIO) * max(livelli_prima)):
                motivi.append(f"taglio_{categoria}")
        if motivi:
            in_difficolta.append(id_cer)
            motivi_per_cer[id_cer] = motivi
    return in_difficolta, motivi_per_cer


def _avversari(storia: Storia) -> dict:
    """Quadro dei concorrenti all'ultimo turno: chi paga meglio ogni tipo di membro, chi ci prende e a chi
    prendiamo persone, classifica della reputazione, chi è in difficoltà."""
    record = storia.ultimo()
    if record is None:
        return {}
    miglior_valore_per_tipo = _miglior_valore_per_tipo(record, storia.registro)
    reputazione = _classifica_reputazione(record)
    in_difficolta, motivi = _cer_in_difficolta(storia, record)
    return {"miglior_valore_per_tipo": miglior_valore_per_tipo,
            "ci_prendono": _conta_passaggi(storia, "usciti", "verso", False),
            "prendiamo_da": _conta_passaggi(storia, "entrati", "da", False),
            "ci_prendono_aziende": _conta_passaggi(storia, "usciti", "verso", True),
            "prendiamo_da_aziende": _conta_passaggi(storia, "entrati", "da", True),
            "reputazione": reputazione,
            "in_difficolta": in_difficolta, "in_difficolta_motivi": motivi}


def _tetto_impresa(record: dict, cfg: config.Config) -> float | None:
    """€/kWh oltre cui un listino imprese non conviene: QUOTA_MAX_AL_MEMBRO della tariffa media (incentivo
    maturato su energia condivisa dell'anno)."""
    incentivo_eur, condivisa_kwh = record["noi"]["incentivo_ytd"], record["noi"]["condivisa_ytd"]
    if incentivo_eur > 0 and condivisa_kwh > 0:
        return cfg.QUOTA_MAX_AL_MEMBRO * incentivo_eur / condivisa_kwh
    return None


def _piano_b(storia: Storia, record: dict, segnali_filtrati: dict, cfg: config.Config) -> list[str]:
    """Azioni del piano B: si accendono solo su segnali attivi e solo a mercato aperto."""
    piano = []
    if not storia.apertura.get("aperto"):
        return piano
    if segnali_filtrati["S1"]["attivo"] or segnali_filtrati["S3"]["attivo"]:
        piano.append("rilancio")
    if segnali_filtrati["S2"]["attivo"]:
        piano.append("seconda_finestra")
        tetto_eur_kwh = _tetto_impresa(record, cfg)
        if tetto_eur_kwh is not None and segnali_filtrati["S3"].get("miglior_eur_kwh", 0) > tetto_eur_kwh:
            piano.append("cambio_mix")
    if segnali_filtrati["S4"]["attivo"]:
        piano.append("difesa_rafforzata")
    if segnali_filtrati["S5"]["attivo"]:
        piano.append("prudenza")
    return piano


def segnali(storia: Storia, cfg: config.Config | None = None) -> dict:
    """Segnali S1-S5 con il filtro dei 2 turni, piano B e avversari, dallo stato della storia.

    Ritorna {"S1".."S5": segnale grezzo del turno più "attivo" (allarme sia ora sia al turno prima),
    "piano_b": [azioni], "avversari": {...}}; {} se la storia è vuota."""
    cfg = cfg or config.C
    record = storia.ultimo()
    if record is None:
        return {}
    segnali_prima = come_dict(storia.turni[-2].get("segnali")) if len(storia.turni) >= 2 else {}
    risultato = {}
    for nome in ("S1", "S2", "S3", "S4", "S5"):
        segnale = dict(come_dict(come_dict(record.get("segnali")).get(nome)))
        segnale["attivo"] = bool(segnale.get("allarme") and come_dict(segnali_prima.get(nome)).get("allarme"))
        risultato[nome] = segnale
    risultato["piano_b"] = _piano_b(storia, record, risultato, cfg)
    risultato["avversari"] = _avversari(storia)
    return risultato


# ------------------------------------------------------------------ persistenza

def _cartella(ctx, match_id) -> tuple[Path, bool]:
    """(cartella della partita, True se la cartella base è stata data in ctx["stato"]["E_cartella"])."""
    base = come_dict(come_dict(ctx).get("stato")).get("E_cartella")
    esplicita = bool(base)
    return Path(base or CARTELLA_BASE) / str(match_id or "senza_match"), esplicita


def _salva(storia: Storia, ctx, tick: int) -> None:
    """Scrive storia.json in modo atomico (file temporaneo + os.replace). Non solleva mai."""
    try:
        cartella, esplicita = _cartella(ctx, storia.match_id)
        if not esplicita and tick >= 0 and (cartella / f"decisione_{tick:03d}.json").exists():
            return  # partita registrata che si sta rigiocando: non si tocca
        cartella.mkdir(parents=True, exist_ok=True)
        temporaneo = cartella / f".{NOME_FILE}.{os.getpid()}.tmp"
        temporaneo.write_text(json.dumps(storia.to_dict(), ensure_ascii=False, separators=(",", ":")))
        os.replace(temporaneo, cartella / NOME_FILE)
    except Exception:  # noqa: BLE001  (salvare non deve mai far perdere il turno)
        log.exception("storia: salvataggio fallito")


def _leggi(file: Path):
    """Contenuto json del file, None se manca o non si legge."""
    try:
        return json.loads(file.read_text())
    except Exception:  # noqa: BLE001
        return None


def _tick_file(file: Path) -> int:
    """Numero del turno dal nome del file (tick_007.json -> 7), -1 se il nome non lo contiene."""
    try:
        return int(file.stem.split("_")[1])
    except (IndexError, ValueError):
        return -1


def _completa(storia: Storia, cartella: Path, fino_a: int | None, match_start: dict, cfg: config.Config) -> Storia:
    """Rigioca dai file tick_XXX/decisione_XXX i turni oltre l'ultimo della storia (e prima di fino_a)."""
    ultimo = storia.turni[-1]["tick"] if storia.turni else -1
    if storia.turni and "decisione" not in storia.turni[-1]:
        decisione = _leggi(cartella / f"decisione_{ultimo:03d}.json")
        if isinstance(decisione, dict):
            _annota_decisione(storia, {"tick": ultimo}, decisione)
    for file_turno in sorted(cartella.glob("tick_*.json"), key=_tick_file):
        tick = _tick_file(file_turno)
        if tick <= ultimo or (fino_a is not None and tick >= fino_a):
            continue
        obs = _leggi(file_turno)
        if not isinstance(obs, dict):
            continue
        obs.setdefault("tick", tick)
        if storia.match_id is None:
            storia.match_id = obs.get("match_id")
        _aggiungi_turno(storia, obs, match_start, cfg)
        decisione = _leggi(cartella / f"decisione_{tick:03d}.json")
        if isinstance(decisione, dict):
            _annota_decisione(storia, obs, decisione)
    return storia


def ricostruisci(cartella, fino_a: int | None = None, cfg: config.Config | None = None,
                 match_start: dict | None = None) -> Storia:
    """Storia ricostruita dai file di una partita (tick_XXX, decisione_XXX, match_start), turni < fino_a.
    Se qualcosa va storto ritorna una storia vuota."""
    try:
        cartella = Path(cartella)
        cfg = cfg or config.C
        match_start = come_dict(match_start) or come_dict(_leggi(cartella / "match_start.json"))
        storia = Storia(match_start.get("match_id"))
        return _completa(storia, cartella, fino_a, match_start, cfg)
    except Exception:  # noqa: BLE001
        log.exception("storia: ricostruzione fallita")
        return Storia()


def _carica(match_id, tick: int, ctx, match_start: dict, cfg: config.Config) -> Storia:
    """Storia del match all'avvio del processo: da storia.json, completata dai file dei turni mancanti."""
    storia = Storia(match_id)
    if tick <= 0:
        return storia
    try:
        cartella, _ = _cartella(ctx, match_id)
        salvata = _leggi(cartella / NOME_FILE)
        if (isinstance(salvata, dict) and salvata.get("versione") == VERSIONE
                and salvata.get("match_id") == match_id):
            storia = Storia.da_dict(salvata)
            storia.turni = [record for record in storia.turni if record["tick"] < tick]
        match_start = match_start or come_dict(_leggi(cartella / "match_start.json"))
        return _completa(storia, cartella, tick, match_start, cfg)
    except Exception:  # noqa: BLE001
        log.exception("storia: caricamento fallito, riparto da zero")
        return Storia(match_id)


# ------------------------------------------------------------------ interfaccia per contesto

def aggiorna(obs: dict, ctx: dict) -> None:
    """Aggiorna storia e registro con l'osservazione e scrive in ctx: storia, registro, fase, apertura, segnali.
    La storia del match vive in ctx["stato"]["E_storia"]; se manca (processo appena partito) o è di un'altra
    partita viene ricaricata dai file. Un errore finisce in ctx["errori"], mai in un'eccezione."""
    if not isinstance(ctx, dict):
        return
    cfg = config.da_contesto(ctx, config.C)
    if not cfg.USA_STORIA:
        return
    try:
        obs = come_dict(obs)
        stato = ctx.setdefault("stato", {})
        if not isinstance(stato, dict):
            stato = ctx["stato"] = {}
        match_start = _match_start(ctx)
        match_id = obs.get("match_id") or match_start.get("match_id")
        tick = _tick(obs)
        storia = stato.get("E_storia")
        if not isinstance(storia, Storia) or storia.match_id != match_id:
            storia = _carica(match_id, tick, ctx, match_start, cfg)
            stato["E_storia"] = storia
        record = _aggiungi_turno(storia, obs, match_start, cfg)
        segnali_turno = segnali(storia, cfg)
        apertura = storia.apertura
        ctx.update(storia=storia, registro=storia.registro, fase=record["fase"], segnali=segnali_turno,
                   apertura={"aperto": bool(apertura.get("aperto")), "data": apertura.get("data"),
                             "turno_apertura": apertura.get("turno_apertura"),
                             "data_apertura": apertura.get("data_apertura")})
        _salva(storia, ctx, record["tick"])
    except Exception as errore:  # noqa: BLE001  (la storia non deve mai far perdere il turno)
        log.exception("storia: aggiornamento fallito")
        ctx.setdefault("errori", []).append(f"storia.aggiorna: {errore!r}"[:ERRORE_MAX_CARATTERI])


def registra_decisione(obs: dict, decisione: dict, ctx: dict) -> None:
    """Ricorda la decisione inviata (offerte con bonus, tipo, CER d'origine e vantaggio di listino; listino,
    permanenza, sociale, campagne) per misurarne l'esito al turno dopo. Se ctx["previsione_offerte"] è un dict
    id -> probabilità di accettazione, la previsione viene salvata con l'offerta e alimenta S5."""
    if not isinstance(ctx, dict) or not config.da_contesto(ctx, config.C).USA_STORIA:
        return
    try:
        storia = come_dict(ctx.get("stato")).get("E_storia")
        if not isinstance(storia, Storia):
            return
        _annota_decisione(storia, obs, decisione, ctx.get("previsione_offerte"))
        _salva(storia, ctx, _tick(come_dict(obs)))
    except Exception as errore:  # noqa: BLE001
        log.exception("storia: registrazione della decisione fallita")
        ctx.setdefault("errori", []).append(f"storia.registra_decisione: {errore!r}"[:ERRORE_MAX_CARATTERI])


def registro(ctx: dict) -> dict:
    """Registro delle persone: id -> {tipo, categoria, kwp, consumo_kwh, cer, libero_dal, visto_tick,
    primo_tick, offerte: [{tick, bonus, esito}], nostro}."""
    registro_persone = come_dict(ctx).get("registro")
    return registro_persone if isinstance(registro_persone, dict) else {}


def mercato_aperto(obs: dict, ctx: dict) -> bool:
    """Senza storia: il mercato è aperto quando fra i candidati compare qualcuno con cer_attuale di un'altra
    CER, o quando tick_start è dalla data di fine del vincolo iniziale in poi."""
    try:
        obs = come_dict(obs)
        if _ci_sono_candidati_di_altre_cer(obs):
            return True
        inizio = data(obs.get("tick_start"))
        fine_vincolo = _data_vincolo(obs, _match_start(ctx), config.da_contesto(ctx, config.C))
        return bool(inizio and fine_vincolo and inizio >= fine_vincolo)
    except Exception:  # noqa: BLE001
        log.exception("storia: mercato_aperto fallito")
        return False


def fase_da_calendario(obs: dict, ctx: dict) -> str | None:
    """Stima della fase senza storia: finale negli ultimi max(2, round(TURNI_FINALI_FRAZIONE × n_ticks)) turni,
    preparazione prima dell'apertura del mercato, altrimenti None (la decide la storia)."""
    try:
        obs, cfg = come_dict(obs), config.da_contesto(ctx, config.C)
        tick, turni_totali = _tick(obs), _numero_turni(obs, _match_start(ctx))
        if turni_totali and tick >= 0 and tick >= turni_totali - _turni_finali(turni_totali, cfg):
            return "finale"
        if not mercato_aperto(obs, ctx):
            return "preparazione"
        return None
    except Exception:  # noqa: BLE001
        log.exception("storia: fase_da_calendario fallita")
        return None
