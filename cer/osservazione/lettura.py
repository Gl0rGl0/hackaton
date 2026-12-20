"""Pacchetto A: lettura robusta dell'osservazione (A4) e limiti uniti a match_start (A5).

`normalizza(obs, ctx)` ricostruisce ogni blocco (limits, cer, members, market.cers, market.candidates,
forecast) con tipi e intervalli controllati. Un campo rotto prende il valore dell'ultimo turno valido
(memoria del match in ctx["stato"], chiavi "A_"), altrimenti un default prudente. Le anomalie sono contate
per campo e rimedio e restituite come lista di stringhe brevi (finiscono in ctx["anomalie"] e nel diario).

I testi liberi (nota, avvisi, motivo) non vengono mai letti: i dict che li contengono sono copiati così come
sono, e solo i campi numerici o strutturali vengono toccati. Nessun numero di scenario: i tetti sono larghi
(tipo di dato, non valori di gioco) e i limiti di gioco si leggono da limits e match_start.

Come è fatto il modulo: `_Lettore` ha un metodo per ogni blocco dell'osservazione, dal campo singolo
(`numero`, `serie_per_fascia`) ai blocchi interi (`limiti`, `cer`, `concorrenti`, `candidati`, `previsioni`).
Ogni metodo riceve il dato grezzo e ritorna quello pulito, annotando le anomalie e aggiornando la memoria.
"""
from __future__ import annotations

import math
from collections import Counter
from dataclasses import dataclass

from cer.comuni import CATEGORIE, FASCE, come_dict, come_lista
from cer.osservazione.analisi import KWP_MAX_TIPO

CANALI = ("immissione", "prelievo")
TIPI_IMPRESA = ("pmi_consumatrice", "pmi_prosumer", "piccola_industria")
ORE_GIORNO = 24

# quante voci di anomalia finiscono nel diario: le altre si riassumono in una riga sola
MAX_ANOMALIE = 60

# rimedi più frequenti (il testo finisce nel diario: non va cambiato)
ULTIMO_VALIDO = "ultimo valido"
DEFAULT = "default"


@dataclass(frozen=True)
class _Intervallo:
    """Valori ammessi per un limite numerico; `intero` dice che il valore pulito va arrotondato a un intero."""
    minimo: float
    massimo: float
    intero: bool = False


# limiti: tipo e intervallo ammesso (larghi: servono solo a riconoscere il dato rotto)
LIMITI_NUMERICI = {
    "listino_max_eur_kwh": _Intervallo(0.0, 10.0),
    "bonus_max_eur": _Intervallo(0.0, 1e6),
    "max_offerte": _Intervallo(0, 10_000, intero=True),
    "max_contatti": _Intervallo(0, 1e6, intero=True),
    "puntata_min_eur": _Intervallo(0.0, 1e5),
    "puntata_max_eur": _Intervallo(0.0, 1e5),
    "permanenza_max_eur_mese": _Intervallo(0.0, 1e5),
    "fido_eur": _Intervallo(0.0, 1e8),
}
# limiti che non sono numeri: hanno un controllo a sé
LIMITI_STRUTTURATI = ("tipi_candidato", "fasce")
LUNGHEZZA_MAX_TIPO = 60                 # caratteri del nome di un tipo di candidato

# cumulati dell'anno (cer.year_to_date): non possono calare da un turno all'altro
CUMULATI_ANNO = ("incentivo_maturato", "incentivo_potenziale", "pagato_imprese", "sociale",
                 "energia_condivisa_kwh", "energia_immessa_kwh")
TOLLERANZA_CUMULATO = 1e-6              # calo ammesso di un cumulato (arrotondamenti)

# tetti larghi dei campi numerici: dicono solo "questo non è un dato plausibile"
TICK_MAX = 1e6
N_TICKS_MAX = 1e5
SCADENZA_MAX_MS = 1e15
CASSA_MAX_CENTS = 1e12                  # cassa e debito, in centesimi
TURNI_PERSI_MAX = 1e6
MEMBRI_MAX = 1e6                        # numero di membri di una CER concorrente
PERMANENZA_MAX_EUR_MESE = 1e5
LISTINO_MAX_MINIMO_EUR_KWH = 1.0        # i premi si controllano almeno fino a 1 €/kWh, anche se il limite è più basso
KWP_MAX_MEMBRO = 5000.0
KWP_MAX_TIPO_IGNOTO = 1000.0            # kWp massimi di un candidato di cui non si conosce il tipo
BATTERIA_MAX_KWH = 5000.0
CONSUMO_ANNUO_MAX_KWH = 1e8
LUNGHEZZA_MAX_ID_CANDIDATO = 64
MAX_CANDIDATI_IN_MEMORIA = 20_000       # oltre, la memoria dei candidati riparte dal turno corrente

# previsione (forecast)
GIORNI_PREVISIONE_MAX = 400
PREZZO_MIN_EUR_MWH = -5000.0
PREZZO_MAX_EUR_MWH = 1e5
PREZZO_DEFAULT_EUR_MWH = 100.0
INDICE_SOLARE_MAX = 2.0
INTENSITA_EVENTO_MAX = 10.0
INTENSITA_EVENTO_DEFAULT = 0.5

# campi che la memoria tiene da un turno all'altro, per blocco
MEMORIA_MEMBRO = ("type", "category", "kwp", "battery_kwh")
MEMORIA_CER = ("id", "cash_cents", "debt_cents", "missed_ticks", "listino", "permanenza")
MEMORIA_CONCORRENTE = ("listino", "permanenza", "members", "fiducia", "reputazione_sociale")
MEMORIA_CANDIDATO = ("type", "category", "kwp", "battery_kwh", "consumo_annuo_stimato_kwh",
                     "quota_spostabile_stimata")
MEMORIA_PREVISIONE = ("giorni", "prezzi_eur_mwh", "indice_solare")


def _numero_valido(valore, minimo: float = -math.inf, massimo: float = math.inf) -> float | None:
    """Numero valido nell'intervallo o None. Accetta stringhe numeriche ('5,5'), rifiuta bool, NaN, inf."""
    if isinstance(valore, bool) or valore is None:
        return None
    if isinstance(valore, str):
        try:
            valore = float(valore.strip().replace(",", "."))
        except ValueError:
            return None
    if not isinstance(valore, (int, float)):
        return None
    come_float = float(valore)
    if not math.isfinite(come_float) or come_float < minimo or come_float > massimo:
        return None
    return come_float


def _categoria_dal_tipo(tipo) -> str:
    """Categoria di ripiego quando quella dichiarata è rotta: i tipi d'impresa sono noti, il resto no."""
    return "impresa" if tipo in TIPI_IMPRESA else "non_impresa"


def _mediana(valori: list[float]) -> float:
    """Valore centrale (quello più alto dei due centrali se sono pari). La lista non deve essere vuota."""
    return sorted(valori)[len(valori) // 2]


def _solo_presenti(oggetto: dict, chiavi: tuple[str, ...]) -> dict:
    """I campi di `chiavi` che in `oggetto` hanno un valore (quello che la memoria tiene per il turno dopo)."""
    return {chiave: oggetto.get(chiave) for chiave in chiavi if oggetto.get(chiave) is not None}


class _Lettore:
    """Pulisce un'osservazione blocco per blocco, contando le anomalie e ricordando gli ultimi valori validi."""

    def __init__(self, ctx: dict):
        self.ctx = ctx if isinstance(ctx, dict) else {}
        stato = self.ctx.get("stato")
        # memoria del match: ultimi valori validi di ogni blocco (chiavi "A_...")
        self.memoria: dict = stato if isinstance(stato, dict) else {}
        self.conteggio: Counter = Counter()

    def anomalia(self, campo: str, rimedio: str) -> None:
        self.conteggio[(campo, rimedio)] += 1

    def anomalie(self) -> list[str]:
        """Righe "campo: n (rimedio)", dalla più frequente; oltre MAX_ANOMALIE una riga riassume le altre."""
        piu_frequenti_prima = sorted(self.conteggio.items(), key=lambda voce: -voce[1])
        righe = [f"{campo}: {volte} ({rimedio})" for (campo, rimedio), volte in piu_frequenti_prima]
        if len(righe) > MAX_ANOMALIE:
            righe = righe[:MAX_ANOMALIE] + [f"altre {len(righe) - MAX_ANOMALIE} voci"]
        return righe

    # ---- campo singolo: valore, ultimo valido, default ----
    def numero(self, campo: str, valore, minimo, massimo, ultimo, default, intero: bool = False):
        """Il valore se è un numero nell'intervallo, altrimenti l'ultimo valido, altrimenti il default."""
        valido = _numero_valido(valore, minimo, massimo)
        if valido is not None:
            if intero:
                return int(round(valido))
            return valore if isinstance(valore, int) else valido  # gli interi (centesimi) restano interi
        if ultimo is not None:
            self.anomalia(campo, ULTIMO_VALIDO)
            return ultimo
        self.anomalia(campo, DEFAULT)
        return default

    def serie_per_fascia(self, campo: str, serie, massimo: float, ultima) -> list:
        """Lista di FASCE numeri in [0, massimo]; i singoli valori rotti prendono quello dell'ultima serie
        valida."""
        if not isinstance(serie, list) or len(serie) != FASCE:
            if isinstance(ultima, list):
                self.anomalia(campo, ULTIMO_VALIDO)
                return list(ultima)
            self.anomalia(campo, DEFAULT)
            return [0.0] * FASCE
        pulita = []
        for fascia, valore in enumerate(serie):
            premio = _numero_valido(valore, 0.0, massimo)
            if premio is None:
                ultima_completa = isinstance(ultima, list) and len(ultima) == FASCE
                self.anomalia(campo, ULTIMO_VALIDO if isinstance(ultima, list) else DEFAULT)
                premio = ultima[fascia] if ultima_completa else 0.0
            pulita.append(premio)
        return pulita

    def listino(self, campo: str, listino, premio_max: float, ultimo) -> dict:
        """Listino completo: per ogni categoria e canale una serie di premi per fascia in [0, premio_max]."""
        listino, ultimo = come_dict(listino), come_dict(ultimo)
        pulito = {}
        for categoria in CATEGORIE:
            premi = come_dict(listino.get(categoria))
            premi_ultimi = come_dict(ultimo.get(categoria))
            pulito[categoria] = {
                canale: self.serie_per_fascia(f"{campo}.{categoria}.{canale}", premi.get(canale), premio_max,
                                              premi_ultimi.get(canale))
                for canale in CANALI}
        return pulito

    def permanenza(self, campo: str, permanenza, ultima) -> dict:
        """Premi di permanenza (€/mese) per non imprese e imprese."""
        permanenza, ultima = come_dict(permanenza), come_dict(ultima)
        return {voce: self.numero(f"{campo}.{voce}", permanenza.get(voce), 0.0, PERMANENZA_MAX_EUR_MESE,
                                  _numero_valido(ultima.get(voce)), 0.0)
                for voce in ("non_impresa_eur_mese", "impresa_eur_mese")}

    def lista_di_oggetti(self, campo: str, lista, solo_oggetti: bool = True) -> list:
        """Una lista resta com'è; ciò che non è una lista diventa una lista vuota. Con `solo_oggetti` le voci
        che non sono dict vengono tolte."""
        if not isinstance(lista, list):
            self.anomalia(campo, "vuota")
            return []
        if solo_oggetti and any(not isinstance(voce, dict) for voce in lista):
            self.anomalia(campo, "voci non oggetto tolte")
            return [voce for voce in lista if isinstance(voce, dict)]
        return lista

    # ---- limiti ----
    def limiti(self, limiti) -> dict:
        """Blocco limits: i limiti numerici rotti prendono l'ultimo valore valido o quello di match_start,
        altrimenti vengono tolti (i default prudenti sono in sicurezza). I campi sconosciuti passano intatti."""
        limiti_match_start = come_dict(come_dict(self.ctx.get("match_start")).get("limits"))
        ultimi = come_dict(self.memoria.get("A_limiti"))
        if limiti is not None and not isinstance(limiti, dict):
            self.anomalia("limits", "non è un oggetto")
        limiti = come_dict(limiti)
        puliti = {chiave: valore for chiave, valore in limiti.items()
                  if chiave not in LIMITI_NUMERICI and chiave not in LIMITI_STRUTTURATI}
        validi: dict = {}   # solo i valori buoni di questo turno: sono quelli che la memoria ricorda
        self._limiti_numerici(limiti, ultimi, limiti_match_start, puliti, validi)
        self._puntata_coerente(puliti)
        if "tipi_candidato" in limiti:
            self._tipi_candidato(limiti["tipi_candidato"], ultimi, puliti, validi)
        if "fasce" in limiti:
            fasce = limiti["fasce"]
            if isinstance(fasce, list) and len(fasce) == FASCE:
                puliti["fasce"] = validi["fasce"] = fasce
            else:
                self.anomalia("limits.fasce", "tolto")
        self.memoria["A_limiti"] = {**ultimi, **validi}
        return puliti

    def _limiti_numerici(self, limiti: dict, ultimi: dict, limiti_match_start: dict, puliti: dict,
                         validi: dict) -> None:
        """Scrive in `puliti` i limiti numerici del turno (e in `validi` quelli arrivati buoni)."""
        for chiave, intervallo in LIMITI_NUMERICI.items():
            if chiave not in limiti or limiti[chiave] is None:
                continue  # assente nel turno: resta assente (i default prudenti sono in sicurezza)
            valore = _numero_valido(limiti[chiave], intervallo.minimo, intervallo.massimo)
            if valore is not None:
                puliti[chiave] = validi[chiave] = int(round(valore)) if intervallo.intero else valore
                continue
            ripiego = _numero_valido(ultimi.get(chiave), intervallo.minimo, intervallo.massimo)
            if ripiego is None:
                ripiego = _numero_valido(limiti_match_start.get(chiave), intervallo.minimo, intervallo.massimo)
            if ripiego is not None:
                self.anomalia(f"limits.{chiave}", ULTIMO_VALIDO)
                puliti[chiave] = int(round(ripiego)) if intervallo.intero else ripiego
            else:
                self.anomalia(f"limits.{chiave}", "tolto")

    def _puntata_coerente(self, puliti: dict) -> None:
        """La puntata minima delle campagne non può superare la massima: in quel caso la massima sale."""
        if "puntata_min_eur" not in puliti or "puntata_max_eur" not in puliti:
            return
        if puliti["puntata_min_eur"] > puliti["puntata_max_eur"]:
            self.anomalia("limits.puntata", "min oltre max: max = min")
            puliti["puntata_max_eur"] = puliti["puntata_min_eur"]

    def _tipi_candidato(self, tipi_grezzi, ultimi: dict, puliti: dict, validi: dict) -> None:
        """Elenco dei tipi di candidato: se anche una sola voce è rotta si torna all'ultimo elenco valido o a
        quello di match_start; se non c'è nessuno dei due restano le voci buone."""
        tipi = [tipo for tipo in come_lista(tipi_grezzi)
                if isinstance(tipo, str) and 0 < len(tipo) <= LUNGHEZZA_MAX_TIPO]
        if not tipi or len(tipi) != len(come_lista(tipi_grezzi)):
            ripiego = come_lista(ultimi.get("tipi_candidato")) or self.tipi_match_start()
            self.anomalia("limits.tipi_candidato", ULTIMO_VALIDO if ripiego else "filtrato")
            tipi = ripiego or tipi
        else:
            validi["tipi_candidato"] = tipi
        puliti["tipi_candidato"] = tipi

    def tipi_match_start(self) -> list:
        """Tipi di candidato dichiarati in match_start (in cima oppure dentro limits)."""
        match_start = come_dict(self.ctx.get("match_start"))
        tipi = match_start.get("tipi_candidato") or come_dict(match_start.get("limits")).get("tipi_candidato")
        return [tipo for tipo in come_lista(tipi) if isinstance(tipo, str)]

    def tipi_ammessi(self) -> set:
        """Tipi riconosciuti per membri e candidati: quelli di match_start più quelli di cui si conosce il kWp."""
        return set(self.tipi_match_start()) | set(KWP_MAX_TIPO)

    # ---- la nostra CER ----
    def membro(self, membro: dict, ultimo: dict, tipi_ammessi: set) -> dict:
        """Un membro della nostra CER: tipo, categoria, kWp, batteria e serie dell'ultimo turno."""
        pulito = dict(membro)
        tipo = membro.get("type")
        if not isinstance(tipo, str) or (tipi_ammessi and tipo not in tipi_ammessi):
            tipo_ultimo = ultimo.get("type")
            self.anomalia("members.type", ULTIMO_VALIDO if tipo_ultimo else "lasciato")
            if tipo_ultimo:
                pulito["type"] = tipo = tipo_ultimo
        categoria = membro.get("category")
        if categoria not in CATEGORIE:
            categoria_ripiego = ultimo.get("category")
            if categoria_ripiego not in CATEGORIE:
                categoria_ripiego = _categoria_dal_tipo(tipo)
            self.anomalia("members.category", ULTIMO_VALIDO if ultimo.get("category") else "dal tipo")
            pulito["category"] = categoria_ripiego
        pulito["kwp"] = self.numero("members.kwp", membro.get("kwp"), 0.0, KWP_MAX_MEMBRO, ultimo.get("kwp"), 0.0)
        pulito["battery_kwh"] = self.numero("members.battery_kwh", membro.get("battery_kwh"), 0.0, BATTERIA_MAX_KWH,
                                            ultimo.get("battery_kwh"), 0.0)
        misure = membro.get("last_tick_kwh")
        if misure is not None and not isinstance(misure, dict):
            self.anomalia("members.last_tick_kwh", "vuoto")
            pulito["last_tick_kwh"] = {"ore": 0, "serie": []}
        elif isinstance(misure, dict) and not isinstance(misure.get("serie"), list):
            self.anomalia("members.last_tick_kwh.serie", "vuota")
            pulito["last_tick_kwh"] = {**misure, "serie": []}
        return pulito

    def membri(self, membri) -> list:
        """Membri della nostra CER: via quelli senza id e i doppioni, gli altri puliti uno per uno."""
        if not isinstance(membri, list):
            self.anomalia("cer.members", "non è una lista: vuota")
            return []
        ultimi = come_dict(self.memoria.get("A_membri"))
        tipi_ammessi = self.tipi_ammessi()
        puliti, id_visti, da_ricordare = [], set(), {}
        for membro in membri:
            if not isinstance(membro, dict) or not isinstance(membro.get("id"), str) or not membro["id"]:
                self.anomalia("cer.members", "senza id: tolto")
                continue
            if membro["id"] in id_visti:
                self.anomalia("cer.members", "duplicato: tolto")
                continue
            id_visti.add(membro["id"])
            pulito = self.membro(membro, come_dict(ultimi.get(membro["id"])), tipi_ammessi)
            puliti.append(pulito)
            da_ricordare[membro["id"]] = {chiave: pulito.get(chiave) for chiave in MEMORIA_MEMBRO}
        self.memoria["A_membri"] = {**ultimi, **da_ricordare}
        return puliti

    def da_inizio_anno(self, cumulati) -> dict:
        """Blocco cer.year_to_date: un cumulato rotto, o che cala rispetto al turno prima, prende l'ultimo
        valore valido; se non c'è viene tolto."""
        ultimi = come_dict(self.memoria.get("A_ytd"))
        if cumulati is not None and not isinstance(cumulati, dict):
            self.anomalia("cer.year_to_date", "non è un oggetto")
        cumulati = come_dict(cumulati)
        puliti = dict(cumulati)
        for chiave in CUMULATI_ANNO:
            if chiave not in cumulati and chiave not in ultimi:
                continue
            valore = _numero_valido(cumulati.get(chiave), 0.0)
            ultimo = _numero_valido(ultimi.get(chiave), 0.0)
            if valore is None:
                if ultimo is not None:
                    self.anomalia(f"cer.year_to_date.{chiave}", ULTIMO_VALIDO)
                    puliti[chiave] = ultimo
                else:
                    self.anomalia(f"cer.year_to_date.{chiave}", "tolto")
                    puliti.pop(chiave, None)
            elif ultimo is not None and valore < ultimo - TOLLERANZA_CUMULATO:  # cumulato che cala: dato rotto
                self.anomalia(f"cer.year_to_date.{chiave}", "cumulato in calo: ultimo valido")
                puliti[chiave] = ultimo
            else:
                puliti[chiave] = valore
        self.memoria["A_ytd"] = {chiave: puliti[chiave] for chiave in CUMULATI_ANNO
                                 if isinstance(puliti.get(chiave), (int, float))}
        return puliti

    def esito_ultimo_turno(self, esito) -> dict:
        """Blocco cer.last_tick: gli elenchi (entrati, usciti, offerte, campagne, errori) sono liste di oggetti
        e i movimenti di cassa un dict di soli numeri. Le voci di `errori` sono testi e passano come sono."""
        if esito is not None and not isinstance(esito, dict):
            self.anomalia("cer.last_tick", "non è un oggetto")
        esito = come_dict(esito)
        pulito = dict(esito)
        for elenco in ("entrati", "usciti", "offerte", "campagne", "errori"):
            if elenco in esito:
                pulito[elenco] = self.lista_di_oggetti(f"cer.last_tick.{elenco}", esito[elenco],
                                                       solo_oggetti=elenco != "errori")
        if "movimenti_cents" in esito:
            movimenti = esito["movimenti_cents"]
            if not isinstance(movimenti, dict):
                self.anomalia("cer.last_tick.movimenti_cents", "vuoto")
                pulito["movimenti_cents"] = {}
            else:
                numerici = {voce: _numero_valido(importo) for voce, importo in movimenti.items()
                            if _numero_valido(importo) is not None}
                if len(numerici) != len(movimenti):
                    self.anomalia("cer.last_tick.movimenti_cents", "voci non numeriche tolte")
                pulito["movimenti_cents"] = numerici
        return pulito

    def cer(self, cer, listino_max: float) -> dict:
        """Blocco cer (la nostra comunità): cassa, debito, listino, permanenza, membri, cumulati dell'anno,
        esito dell'ultimo turno ed estratti mensili."""
        ultimo = come_dict(self.memoria.get("A_cer"))
        if not isinstance(cer, dict):
            self.anomalia("cer", "non è un oggetto")
            cer = {}
        pulita = dict(cer)
        if not isinstance(cer.get("id"), str):
            id_ripiego = ultimo.get("id") or come_dict(self.ctx.get("match_start")).get("cer_id")
            if id_ripiego:
                self.anomalia("cer.id", ULTIMO_VALIDO)
                pulita["id"] = id_ripiego
        pulita["cash_cents"] = self.numero("cer.cash_cents", cer.get("cash_cents"), -CASSA_MAX_CENTS,
                                           CASSA_MAX_CENTS, ultimo.get("cash_cents"), 0)
        pulita["debt_cents"] = self.numero("cer.debt_cents", cer.get("debt_cents"), 0.0, CASSA_MAX_CENTS,
                                           ultimo.get("debt_cents"), 0)
        if "missed_ticks" in cer:
            pulita["missed_ticks"] = self.numero("cer.missed_ticks", cer.get("missed_ticks"), 0, TURNI_PERSI_MAX,
                                                 ultimo.get("missed_ticks"), 0, intero=True)
        premio_max = max(listino_max, LISTINO_MAX_MINIMO_EUR_KWH)
        pulita["listino"] = self.listino("cer.listino", cer.get("listino"), premio_max, ultimo.get("listino"))
        pulita["permanenza"] = self.permanenza("cer.permanenza", cer.get("permanenza"), ultimo.get("permanenza"))
        pulita["members"] = self.membri(cer.get("members"))
        pulita["year_to_date"] = self.da_inizio_anno(cer.get("year_to_date"))
        pulita["last_tick"] = self.esito_ultimo_turno(cer.get("last_tick"))
        if "estratti_mensili" in cer:
            pulita["estratti_mensili"] = self.lista_di_oggetti("cer.estratti_mensili", cer["estratti_mensili"])
        self.memoria["A_cer"] = _solo_presenti(pulita, MEMORIA_CER)
        return pulita

    # ---- mercato ----
    def concorrenti(self, concorrenti, listino_max: float) -> list:
        """Blocco market.cers: le altre comunità, con listino, permanenza, numero di membri, fiducia e
        reputazione sociale. Via quelle senza id e i doppioni."""
        if not isinstance(concorrenti, list):
            self.anomalia("market.cers", "non è una lista: vuota")
            return []
        ultimi = come_dict(self.memoria.get("A_cers"))
        premio_max = max(listino_max, LISTINO_MAX_MINIMO_EUR_KWH)
        puliti, da_ricordare, id_visti = [], {}, set()
        for concorrente in concorrenti:
            senza_id = not isinstance(concorrente, dict) or not isinstance(concorrente.get("id"), str)
            if senza_id or concorrente["id"] in id_visti:
                self.anomalia("market.cers", "senza id o duplicata: tolta")
                continue
            id_visti.add(concorrente["id"])
            pulito = self.concorrente(concorrente, come_dict(ultimi.get(concorrente["id"])), premio_max)
            puliti.append(pulito)
            da_ricordare[concorrente["id"]] = _solo_presenti(pulito, MEMORIA_CONCORRENTE)
        self.memoria["A_cers"] = {**ultimi, **da_ricordare}
        return puliti

    def concorrente(self, concorrente: dict, ultimo: dict, premio_max: float) -> dict:
        """Una comunità concorrente: si puliscono solo i campi presenti (o già visti nei turni prima)."""
        pulito = dict(concorrente)
        if "listino" in concorrente or "listino" in ultimo:
            pulito["listino"] = self.listino("market.cers.listino", concorrente.get("listino"), premio_max,
                                             ultimo.get("listino"))
        if "permanenza" in concorrente or "permanenza" in ultimo:
            pulito["permanenza"] = self.permanenza("market.cers.permanenza", concorrente.get("permanenza"),
                                                   ultimo.get("permanenza"))
        if "members" in concorrente:
            pulito["members"] = self.numero("market.cers.members", concorrente.get("members"), 0, MEMBRI_MAX,
                                            ultimo.get("members"), 0, intero=True)
        for indice in ("fiducia", "reputazione_sociale"):
            if indice in concorrente:
                pulito[indice] = self.numero(f"market.cers.{indice}", concorrente.get(indice), 0.0, 1.0,
                                             ultimo.get(indice), 0.0)
        return pulito

    def candidati(self, candidati) -> list:
        """Blocco market.candidates: via quelli senza id (o con id troppo lungo) e i doppioni."""
        if not isinstance(candidati, list):
            self.anomalia("market.candidates", "non è una lista: vuota")
            return []
        ultimi = come_dict(self.memoria.get("A_cand"))
        tipi_ammessi = self.tipi_ammessi()
        puliti, da_ricordare, id_visti = [], {}, set()
        for candidato in candidati:
            if (not isinstance(candidato, dict) or not isinstance(candidato.get("id"), str) or not candidato["id"]
                    or len(candidato["id"]) > LUNGHEZZA_MAX_ID_CANDIDATO):
                self.anomalia("market.candidates", "senza id: tolto")
                continue
            if candidato["id"] in id_visti:
                self.anomalia("market.candidates", "duplicato: tolto")
                continue
            id_visti.add(candidato["id"])
            pulito = self.candidato(candidato, come_dict(ultimi.get(candidato["id"])), tipi_ammessi)
            puliti.append(pulito)
            da_ricordare[candidato["id"]] = _solo_presenti(pulito, MEMORIA_CANDIDATO)
        if len(ultimi) + len(da_ricordare) > MAX_CANDIDATI_IN_MEMORIA:  # memoria limitata nel tempo
            ultimi = {}
        self.memoria["A_cand"] = {**ultimi, **da_ricordare}
        return puliti

    def candidato(self, candidato: dict, ultimo: dict, tipi_ammessi: set) -> dict:
        """Un candidato del mercato: tipo, categoria, kWp, batteria, stime di consumo e provenienza."""
        pulito = dict(candidato)
        tipo = candidato.get("type")
        if not isinstance(tipo, str) or tipo not in tipi_ammessi:
            if ultimo.get("type"):
                self.anomalia("market.candidates.type", ULTIMO_VALIDO)
                pulito["type"] = tipo = ultimo["type"]
            else:  # senza tipo il candidato non si può valutare: la strategia lo scarta
                self.anomalia("market.candidates.type", "lasciato")
        if candidato.get("category") not in CATEGORIE:
            self.anomalia("market.candidates.category", "dal tipo")
            pulito["category"] = ultimo.get("category") or _categoria_dal_tipo(tipo)
        kwp_max = KWP_MAX_TIPO.get(tipo, KWP_MAX_TIPO_IGNOTO) if isinstance(tipo, str) else KWP_MAX_TIPO_IGNOTO
        pulito["kwp"] = self.numero("market.candidates.kwp", candidato.get("kwp"), 0.0, kwp_max,
                                    ultimo.get("kwp"), 0.0)
        pulito["battery_kwh"] = self.numero("market.candidates.battery_kwh", candidato.get("battery_kwh"), 0.0,
                                            BATTERIA_MAX_KWH, ultimo.get("battery_kwh"), 0.0)
        if "consumo_annuo_stimato_kwh" in candidato:
            pulito["consumo_annuo_stimato_kwh"] = self.numero(
                "market.candidates.consumo_annuo_stimato_kwh", candidato.get("consumo_annuo_stimato_kwh"),
                0.0, CONSUMO_ANNUO_MAX_KWH, ultimo.get("consumo_annuo_stimato_kwh"), None)
        if "quota_spostabile_stimata" in candidato:
            pulito["quota_spostabile_stimata"] = self.numero(
                "market.candidates.quota_spostabile_stimata", candidato.get("quota_spostabile_stimata"), 0.0, 1.0,
                ultimo.get("quota_spostabile_stimata"), None)
        for chiave in ("cer_attuale", "libero_dal"):
            if chiave in candidato and candidato[chiave] is not None and not isinstance(candidato[chiave], str):
                self.anomalia(f"market.candidates.{chiave}", "tolto")
                pulito[chiave] = None
        return pulito

    # ---- previsione (forecast) ----
    def griglia_oraria(self, campo: str, griglia, minimo: float, massimo: float, ultima, default: float) -> list:
        """Giorni x 24 ore. Un valore rotto prende la mediana della stessa ora negli altri giorni,
        poi il valore dell'ultima previsione valida per quell'ora, poi il default."""
        if not isinstance(griglia, list):
            if griglia is not None:
                self.anomalia(campo, "non è una lista")
            return list(ultima) if isinstance(ultima, list) else []
        giorni = []   # ogni giorno: 24 valori, None dove il dato è rotto o manca
        for giorno in griglia:
            if not isinstance(giorno, list):
                self.anomalia(campo, "giorno rotto")
                giorno = []
            validi = [_numero_valido(valore, minimo, massimo) for valore in giorno[:ORE_GIORNO]]
            giorni.append(validi + [None] * max(0, ORE_GIORNO - len(giorno)))
        ripiego_per_ora = [self._ripiego_ora(ora, giorni, ultima, minimo, massimo, default)
                           for ora in range(ORE_GIORNO)]
        for giorno in giorni:
            for ora in range(ORE_GIORNO):
                if giorno[ora] is None:
                    self.anomalia(campo, "mediana dell'ora")
                    giorno[ora] = ripiego_per_ora[ora]
        return giorni

    @staticmethod
    def _ripiego_ora(ora: int, giorni: list, ultima, minimo: float, massimo: float, default: float) -> float:
        """Valore da mettere al posto di un dato rotto a una certa ora: la mediana di quell'ora negli altri
        giorni, poi nell'ultima previsione valida, poi il default."""
        validi_ora = [giorno[ora] for giorno in giorni if giorno[ora] is not None]
        if validi_ora:
            return _mediana(validi_ora)
        dell_ultima = [_numero_valido(giorno[ora], minimo, massimo) for giorno in come_lista(ultima)
                       if isinstance(giorno, list) and len(giorno) > ora]
        validi_ultima = [valore for valore in dell_ultima if valore is not None]
        return _mediana(validi_ultima) if validi_ultima else default

    def eventi(self, eventi) -> list:
        """Eventi meteo della previsione: via le voci senza tipo, intensità rotta al valore di default."""
        if not isinstance(eventi, list):
            self.anomalia("forecast.eventi", "vuota")
            return []
        con_tipo = [evento for evento in eventi if isinstance(evento, dict) and isinstance(evento.get("tipo"), str)]
        if len(con_tipo) != len(eventi):
            self.anomalia("forecast.eventi", "voci rotte tolte")
        puliti = []
        for evento in con_tipo:
            if "intensita" in evento:
                intensita = _numero_valido(evento["intensita"], 0.0, INTENSITA_EVENTO_MAX)
                if intensita is None:
                    self.anomalia("forecast.eventi.intensita", DEFAULT)
                    intensita = INTENSITA_EVENTO_DEFAULT
                evento = {**evento, "intensita": intensita}
            puliti.append(evento)
        return puliti

    def previsioni(self, previsioni) -> dict:
        """Blocco forecast: giorni del turno, prezzi e indice solare ora per ora, eventi."""
        ultime = come_dict(self.memoria.get("A_forecast"))
        if previsioni is not None and not isinstance(previsioni, dict):
            self.anomalia("forecast", "non è un oggetto")
        previsioni = come_dict(previsioni)
        pulite = dict(previsioni)  # avvisi e altri testi restano come sono, non letti
        if "giorni" in previsioni or "giorni" in ultime:
            pulite["giorni"] = self.numero("forecast.giorni", previsioni.get("giorni"), 1, GIORNI_PREVISIONE_MAX,
                                           ultime.get("giorni"), 1, intero=True)
        if "prezzi_eur_mwh" in previsioni:
            pulite["prezzi_eur_mwh"] = self.griglia_oraria(
                "forecast.prezzi_eur_mwh", previsioni["prezzi_eur_mwh"], PREZZO_MIN_EUR_MWH, PREZZO_MAX_EUR_MWH,
                ultime.get("prezzi_eur_mwh"), PREZZO_DEFAULT_EUR_MWH)
        if "indice_solare" in previsioni:
            pulite["indice_solare"] = self.griglia_oraria(
                "forecast.indice_solare", previsioni["indice_solare"], 0.0, INDICE_SOLARE_MAX,
                ultime.get("indice_solare"), 0.0)
        if "eventi" in previsioni:
            pulite["eventi"] = self.eventi(previsioni["eventi"])
        self.memoria["A_forecast"] = {chiave: pulite[chiave] for chiave in MEMORIA_PREVISIONE if chiave in pulite}
        return pulite

    # ---- campi in cima all'osservazione ----
    def tempi_del_turno(self, obs: dict, pulita: dict) -> None:
        """Scrive in `pulita` numero del turno, numero di turni, date e scadenza."""
        match_start = come_dict(self.ctx.get("match_start"))
        ultimo_tick = self.memoria.get("A_tick")
        tick_atteso = (ultimo_tick + 1) if isinstance(ultimo_tick, int) else None
        pulita["tick"] = self.numero("tick", obs.get("tick"), 0, TICK_MAX, tick_atteso, 0, intero=True)
        self.memoria["A_tick"] = pulita["tick"]
        if "n_ticks" in obs or match_start.get("n_ticks") is not None:
            n_ticks_noto = _numero_valido(match_start.get("n_ticks"), 1, N_TICKS_MAX) or self.memoria.get("A_n_ticks")
            pulita["n_ticks"] = self.numero("n_ticks", obs.get("n_ticks"), 1, N_TICKS_MAX, n_ticks_noto,
                                            max(pulita["tick"] + 1, 1), intero=True)
            self.memoria["A_n_ticks"] = pulita["n_ticks"]
        for chiave in ("tick_start", "tick_end", "match_id"):
            if chiave in obs and obs[chiave] is not None and not isinstance(obs[chiave], str):
                self.anomalia(chiave, "tolto")
                pulita.pop(chiave)
        if "deadline_ms" in obs:
            pulita["deadline_ms"] = self.numero("deadline_ms", obs.get("deadline_ms"), 0, SCADENZA_MAX_MS, None, 0)


def normalizza(obs: dict, ctx: dict | None = None) -> dict:
    """Osservazione con ogni blocco controllato e riparato (nuovo dict: obs non viene toccata).
    Le anomalie vanno in ctx["anomalie"] (lista di stringhe "campo: n (rimedio)") e il loro numero totale in
    ctx["anomalie_n"]."""
    ctx = ctx if isinstance(ctx, dict) else {}
    lettore = _Lettore(ctx)
    if not isinstance(obs, dict):
        lettore.anomalia("osservazione", "non è un oggetto")
        obs = {}
    pulita = dict(obs)
    lettore.tempi_del_turno(obs, pulita)
    pulita["limits"] = lettore.limiti(obs.get("limits"))
    listino_max = _numero_valido(pulita["limits"].get("listino_max_eur_kwh"), 0.0) or LISTINO_MAX_MINIMO_EUR_KWH
    pulita["cer"] = lettore.cer(obs.get("cer"), listino_max)
    mercato = obs.get("market")
    if mercato is not None and not isinstance(mercato, dict):
        lettore.anomalia("market", "non è un oggetto")
    mercato = come_dict(mercato)
    pulita["market"] = {**mercato, "cers": lettore.concorrenti(mercato.get("cers"), listino_max),
                        "candidates": lettore.candidati(mercato.get("candidates"))}
    if "forecast" in obs or lettore.memoria.get("A_forecast"):
        pulita["forecast"] = lettore.previsioni(obs.get("forecast"))
    ctx["anomalie"] = lettore.anomalie()
    ctx["anomalie_n"] = sum(lettore.conteggio.values())
    return pulita


def controlla(obs: dict, ctx: dict) -> list[str]:
    """Controlla e ripara l'osservazione SUL POSTO (stesso dict, contenuto normalizzato), così strategia e moduli
    chiamati dopo contesto.prepara leggono dati puliti senza cambiare le firme. Ritorna le anomalie (A4).
    agente.py salva l'osservazione grezza prima di chiamare contesto.prepara."""
    pulita = normalizza(obs, ctx)
    if isinstance(obs, dict):
        obs.clear()
        obs.update(pulita)
    return list(ctx.get("anomalie") or []) if isinstance(ctx, dict) else []


def limiti(obs: dict, ctx: dict) -> dict:
    """limits del turno uniti a quelli di match_start (A5): il turno vince, match_start riempie i buchi
    (permanenza_max_eur_mese manca nei turni) e tipi_candidato può stare in cima a match_start."""
    match_start = come_dict(come_dict(ctx).get("match_start"))
    uniti = dict(come_dict(match_start.get("limits")))
    if "tipi_candidato" not in uniti and isinstance(match_start.get("tipi_candidato"), list):
        uniti["tipi_candidato"] = match_start["tipi_candidato"]
    limiti_turno = come_dict(come_dict(obs).get("limits"))
    uniti.update({chiave: valore for chiave, valore in limiti_turno.items() if valore is not None})
    return uniti
