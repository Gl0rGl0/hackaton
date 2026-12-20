"""Pacchetto C: listino di partenza (C5), limite di variazione per voce (C3), prezzo di tenuta delle imprese (C6),
retention a MARGINE_RETENTION (C7). Chiamato da strategia.decide solo con USA_APERTURA.

- obiettivo (prima dei tetti): fino all'apertura i premi attesi del turno restano entro QUOTA_PARTENZA dell'acconto
  atteso (livello sostenibile tutto l'inverno); dall'apertura il prelievo diurno delle imprese non scende sotto il
  livello che vale MARGINE_RETENTION volte il miglior concorrente (listini altrui: mediana degli ultimi 2 turni)
  per ogni azienda con valore in avanti positivo, entro QUOTA_MAX_AL_MEMBRO del suo valore in avanti; retention
  delle famiglie libere con margine in avanti positivo se il guadagno atteso supera il costo.
- limita_variazione (dopo i tetti): ogni voce fra −CALO_MAX_VOCE e +AUMENTO_MAX_VOCE del listino attuale
  (obs.cer.listino); da zero è ammesso un primo valore; prima dell'apertura solo aumenti; la tenuta fa da pavimento
  e può superare il +30%. Semaforo: giallo/arancione solo la tenuta sale; rosso nessun aumento e un solo taglio
  libero per episodio.
- marginali_listino: media mobile su 2 turni dei valori marginali (USA_APERTURA) e scenari meteo (USA_METEO).
Listino d'attacco (C8): non ancora fatto. Memoria in ctx["stato"] con chiavi "C_*", per turno (idempotente).
Mai eccezioni verso decide: ogni parte è protetta e in caso di errore lascia il listino com'è.

Il listino è {categoria: {"immissione": [€/kWh per fascia], "prelievo": [...]}} e viene modificato sul posto.
Le note per il diario vanno in info["C"]; i livelli di tenuta, voce per voce, in info["C_tenuta_voci"]
("impresa.prelievo.3" -> €/kWh), dove limita_variazione li ritrova e li usa come pavimento.
"""
from __future__ import annotations

import dataclasses
import math
import statistics
from typing import NamedTuple

from cer import config, mercato
from cer.comuni import CATEGORIE, FASCE, come_dict, come_lista, limite, numero
from cer.osservazione.analisi import Analisi

CANALI = ("immissione", "prelievo")
LIVELLI_SEMAFORO = ("verde", "giallo", "arancione", "rosso")

EPS = 1e-4                     # sotto questo (€/kWh) una voce del listino attuale conta come zero
QUOTA_PARTENZA = 0.50          # premi attesi su acconto atteso fino all'apertura (C5)
P_USCITA = 0.5                 # probabilità di perdere un membro non difeso (retention C7)
GIORNO_RISERVA = (2, 3)        # fasce diurne (8-16) se non si conosce la produzione dei nostri impianti
QUOTA_PICCO_DIURNO = 0.25      # è diurna una fascia con almeno questa quota della produzione della fascia migliore
GIORNI_MESE = 30.4             # giorni medi di un mese
DECIMALI_LISTINO = 4           # le voci del listino (€/kWh) hanno quattro decimali
VOCI_PER_EURO = 1e4            # 1 / 0,0001: serve ad arrotondare per eccesso al quarto decimale
LISTINO_MAX_DI_RISERVA = 0.3   # €/kWh, se limits non porta listino_max_eur_kwh
PERMANENZA_MAX_EUR_MESE = 50   # tetto di plausibilità del premio di permanenza
TICK_MAX = 100_000             # tetto di plausibilità del numero del turno
KWP_MAX_MEMBRO = 5000          # tetto di plausibilità dei kWp di un membro
FRAZIONE_IMMESSA_ALTRO = 0.6   # quota di produzione immessa per un tipo che non è in mercato.FRAZIONE_IMMESSA
PASSI_BISEZIONE = 40           # dimezzamenti nella ricerca del livello di tenuta
TURNI_MEMORIA_CONCORRENTI = 3  # i listini dei concorrenti si ricordano per questi turni
VALORE_TRASCURABILE_EUR = 1e-6  # un listino che al membro vale meno di così non si scala
TOLLERANZA_VOCE = 1e-9         # differenza oltre cui una voce conta come corretta dal limite
P_MALTEMPO_MAX = 0.6           # tetto alla probabilità di maltempo letta dal contesto

_stato_locale: dict = {}       # memoria se ctx non porta "stato"


# ------------------------------------------------------------------ letture dal contesto e dall'osservazione

def _stato(ctx) -> dict:
    """La memoria della partita (ctx["stato"]) o, se manca, una memoria del processo."""
    stato_partita = come_dict(ctx).get("stato")
    return stato_partita if isinstance(stato_partita, dict) else _stato_locale


def _tick(obs) -> int:
    return int(numero(come_dict(obs).get("tick"), 0, TICK_MAX))


def _listino_max(obs: dict) -> float:
    """Valore massimo ammesso per una voce del listino (€/kWh)."""
    return numero(limite(obs, "listino_max_eur_kwh", LISTINO_MAX_DI_RISERVA))


def _listino_attuale(obs: dict, listino_max: float) -> dict:
    """Il listino in vigore (obs.cer.listino) con ogni voce resa un numero fra 0 e listino_max e ogni canale
    portato a FASCE voci (zero dove mancano)."""
    listino_letto = come_dict(come_dict(obs.get("cer")).get("listino"))
    listino_pulito = {}
    for categoria in CATEGORIE:
        voci_categoria = come_dict(listino_letto.get(categoria))
        listino_pulito[categoria] = {}
        for canale in CANALI:
            voci = (come_lista(voci_categoria.get(canale)) + [0.0] * FASCE)[:FASCE]
            listino_pulito[categoria][canale] = [numero(voce, 0, listino_max) for voce in voci]
    return listino_pulito


def _sta_in_una_cer(candidato) -> bool:
    cer_attuale = come_dict(candidato).get("cer_attuale")
    return isinstance(cer_attuale, str) and bool(cer_attuale)


def aperto(obs: dict, ctx: dict) -> bool:
    """Mercato aperto: dal contesto (E) o, se manca, da un candidato con cer_attuale. Una volta aperto resta aperto
    (il turno di apertura è in memoria, "C_aperto_dal")."""
    memoria = _stato(ctx)
    tick = _tick(obs)
    visto_aperto = come_dict(come_dict(ctx).get("apertura")).get("aperto") is True
    if not visto_aperto:
        visto_aperto = any(_sta_in_una_cer(candidato)
                           for candidato in come_lista(come_dict(obs.get("market")).get("candidates")))
    aperto_dal = memoria.get("C_aperto_dal")
    if visto_aperto and (aperto_dal is None or tick < aperto_dal):
        memoria["C_aperto_dal"] = aperto_dal = tick
    return aperto_dal is not None and tick >= aperto_dal


def _semaforo(ctx) -> str:
    """Livello del semaforo di cassa scritto nel contesto; "verde" se manca o non è un livello noto."""
    livello = come_dict(come_dict(ctx).get("semaforo")).get("livello")
    return livello if livello in LIVELLI_SEMAFORO else "verde"


def _margine(ctx, cfg: config.Config) -> float:
    """Di quanto il nostro valore deve superare il miglior concorrente (1,10; 1,20 col segnale del piano B
    "difesa_rafforzata")."""
    piano_b = come_lista(come_dict(come_dict(ctx).get("segnali")).get("piano_b"))
    return cfg.MARGINE_RETENTION_ALLARME if "difesa_rafforzata" in piano_b else cfg.MARGINE_RETENTION


def _fasce_diurne(analisi: Analisi) -> tuple[int, ...]:
    """Le fasce in cui i nostri impianti producono (almeno QUOTA_PICCO_DIURNO della fascia migliore);
    GIORNO_RISERVA se la produzione per kWp non si conosce."""
    kwh_per_kwp = list(getattr(analisi, "kwh_per_kwp_giorno", []) or [])
    if len(kwh_per_kwp) == FASCE and max(kwh_per_kwp) > 0:
        diurne = tuple(fascia for fascia in range(FASCE)
                       if kwh_per_kwp[fascia] >= QUOTA_PICCO_DIURNO * max(kwh_per_kwp))
        if diurne:
            return diurne
    return GIORNO_RISERVA


# ------------------------------------------------------------------ concorrenti (mediana di 2 turni)

def _concorrenti(obs: dict, ctx: dict) -> list[tuple[list[dict], list[dict]]]:
    """Per ogni concorrente (listini, permanenze) di oggi e, se c'era, del turno prima: il confronto si fa sulla
    mediana dei due. Tiene in memoria ("C_conc") i listini degli ultimi turni."""
    memoria = _stato(ctx)
    tick = _tick(obs)
    listini_per_turno = memoria.setdefault("C_conc", {})
    nostro_id = come_dict(obs.get("cer")).get("id")
    oggi = {id_cer: (listino_cer, permanenza_cer)
            for id_cer, listino_cer, permanenza_cer in mercato.listini_concorrenti(obs, nostro_id)}
    listini_per_turno[tick] = oggi
    for turno in [turno for turno in listini_per_turno if turno < tick - TURNI_MEMORIA_CONCORRENTI]:
        del listini_per_turno[turno]
    ieri = listini_per_turno.get(tick - 1, {})
    concorrenti = []
    for id_cer, (listino_cer, permanenza_cer) in oggi.items():
        listini, permanenze = [listino_cer], [permanenza_cer]
        if id_cer in ieri:
            listini.append(ieri[id_cer][0])
            permanenze.append(ieri[id_cer][1])
        concorrenti.append((listini, permanenze))
    return concorrenti


def _valore_miglior_concorrente(concorrenti, categoria: str, immissione_kwh, prelievo_kwh, mesi_turno: float) -> float:
    """Quanto vale nel turno, per chi immette e preleva questi kWh, il concorrente che paga di più (premi del
    listino più permanenza; per ogni concorrente la mediana dei suoi ultimi listini). Zero senza concorrenti."""
    migliore = 0.0
    for listini, permanenze in concorrenti:
        valori = [mercato.valore_listino(listino_cer, categoria, immissione_kwh, prelievo_kwh)
                  + permanenza_cer[categoria] * mesi_turno
                  for listino_cer, permanenza_cer in zip(listini, permanenze)]
        migliore = max(migliore, statistics.median(valori))
    return migliore


# ------------------------------------------------------------------ valore in avanti

# riserva prudente se valore.in_avanti manca o torna zero: incentivo lordo annuo per tipo (circa 70% delle stime
# della sezione 2a) e peso dei mesi che restano
_ANNUO_RISERVA = {"piccola_industria": 3600.0, "produttore_immissione_totale": 1500.0, "pmi_consumatrice": 900.0,
                  "pmi_prosumer": 500.0, "famiglia_prosumer": 80.0, "famiglia_consumatrice": 60.0}
_ANNUO_RISERVA_ALTRO = 60.0     # tipo sconosciuto: come una famiglia consumatrice
_PESO_MESI = [1, 3, 5, 7, 12, 13, 13, 13, 11, 10, 7, 5]   # quanto pesa ogni mese (gennaio..dicembre) sull'anno
_PRUDENZA_RISERVA = 0.8         # la stima di riserva si sconta ancora del 20%


def _valore_in_avanti(membro: dict, analisi: Analisi, obs: dict, ctx: dict) -> float:
    """Incentivo lordo (€) che il membro porta da questo turno a fine partita: valore.in_avanti sul suo consumo
    misurato, oppure la stima di riserva per tipo sui mesi che restano."""
    consumo_annuo_kwh = sum(membro.get("prelievo") or []) * 365 / max(analisi.giorni, 1.0)
    profilo = {"tipo": membro.get("tipo"), "kwp": numero(membro.get("kwp")), "consumo_kwh": consumo_annuo_kwh,
               "misurato": True, "dal": str(obs.get("tick_start") or "")[:10] or None, "tariffa": analisi.tariffa}
    try:
        from cer.offerte import valore
        incentivo_eur = numero(come_dict(valore.in_avanti(profilo, ctx)).get("incentivo_eur"))
        if incentivo_eur > 0:
            return incentivo_eur
    except Exception:  # noqa: BLE001
        pass
    mese = int(numero(str(obs.get("tick_start") or "")[5:7], 1, 12, 1))
    quota_anno_rimasta = sum(_PESO_MESI[mese - 1:]) / sum(_PESO_MESI)
    annuo_eur = _ANNUO_RISERVA.get(str(membro.get("tipo")), _ANNUO_RISERVA_ALTRO)
    return annuo_eur * quota_anno_rimasta * _PRUDENZA_RISERVA


# ------------------------------------------------------------------ C5: listino di partenza

def _premi_ed_entrata_dai_membri(listino: dict, analisi: Analisi, membri: list) -> tuple[float, float]:
    """(premi che il listino paga nel turno, incentivo atteso nel turno) dalle serie dei nostri membri."""
    premi = sum(mercato.valore_listino(listino, membro["categoria"], membro["immissione"], membro["prelievo"])
                for membro in membri)
    ore_turno_su_osservate = analisi.giorni * 24 / max(analisi.ore_osservate, 1)
    entrata = analisi.tariffa * sum(analisi.condivisa_per_fascia) * ore_turno_su_osservate
    return premi, entrata


def _premi_ed_entrata_dagli_impianti(listino: dict, analisi: Analisi, obs: dict) -> tuple[float, float]:
    """Come sopra al primo turno, senza serie: immissione stimata dagli impianti e dal sole previsto, tutta
    condivisa (nei limiti del valore marginale dell'immissione)."""
    sole = mercato.solare_fasce(obs)
    premi, immissione_condivisa_kwh = 0.0, 0.0
    for membro in come_lista(come_dict(obs.get("cer")).get("members")):
        membro = come_dict(membro)
        kwp = numero(membro.get("kwp"), 0, KWP_MAX_MEMBRO)
        if kwp <= 0:
            continue
        categoria = "impresa" if membro.get("category") == "impresa" else "non_impresa"
        frazione_immessa = mercato.FRAZIONE_IMMESSA.get(str(membro.get("type")), FRAZIONE_IMMESSA_ALTRO)
        immissione_kwh = [kwp * frazione_immessa * mercato.PR_FOTOVOLTAICO * sole[fascia] for fascia in range(FASCE)]
        premi += sum(listino[categoria]["immissione"][fascia] * immissione_kwh[fascia] for fascia in range(FASCE))
        immissione_condivisa_kwh += sum(immissione_kwh[fascia] * min(1.0, analisi.marginale_immissione[fascia])
                                        for fascia in range(FASCE))
    return premi, analisi.tariffa * immissione_condivisa_kwh


def _partenza(listino: dict, analisi: Analisi, obs: dict, membri: list, note: dict, cfg: config.Config) -> None:
    """C5: fino all'apertura premi attesi del turno entro QUOTA_PARTENZA dell'acconto atteso. Se li superano,
    tutto il listino si scala in proporzione."""
    if membri:
        premi, entrata = _premi_ed_entrata_dai_membri(listino, analisi, membri)
    else:  # primo turno, nessuna serie: immissione stimata dagli impianti e dal sole previsto, tutta condivisa
        premi, entrata = _premi_ed_entrata_dagli_impianti(listino, analisi, obs)
    tetto = QUOTA_PARTENZA * cfg.QUOTA_ACCONTO * entrata
    note["partenza"] = {"premi": round(premi, 2), "tetto": round(tetto, 2)}
    if premi > tetto and premi > 0:
        fattore = max(tetto, 0.0) / premi
        for categoria in CATEGORIE:
            for canale in CANALI:
                listino[categoria][canale] = [round(voce * fattore, DECIMALI_LISTINO)
                                              for voce in listino[categoria][canale]]
        note["partenza"]["fattore"] = round(fattore, 3)


# ------------------------------------------------------------------ C6: tenuta delle imprese

def _con_livello(listino: dict, categoria: str, fasce, livello: float, canale: str = "prelievo") -> dict:
    """Copia del listino con le voci `fasce` del canale della categoria portate almeno a `livello`."""
    listino_alzato = {una_categoria: {un_canale: list(voci) for un_canale, voci in listino[una_categoria].items()}
                      for una_categoria in listino}
    for fascia in fasce:
        listino_alzato[categoria][canale][fascia] = max(listino_alzato[categoria][canale][fascia], livello)
    return listino_alzato


class _ImpresaDaTenere(NamedTuple):
    membro: dict
    incentivo_eur: float     # valore in avanti: incentivo che porta da qui a fine partita
    obiettivo_eur: float     # valore nel turno a cui il nostro listino deve arrivare per tenerla


@dataclasses.dataclass(frozen=True)
class _Leva:
    """Una leva della tenuta vista da un'impresa: le voci `fasce` del canale del listino delle imprese, alzate
    tutte almeno allo stesso livello."""
    listino: dict
    canale: str
    fasce: tuple
    membro: dict
    permanenza_turno_eur: float

    def valore_con(self, livello: float) -> float:
        """Valore nel turno per l'impresa (premi del listino più permanenza) con la leva a `livello`."""
        listino_alzato = _con_livello(self.listino, "impresa", self.fasce, livello, self.canale)
        premi = mercato.valore_listino(listino_alzato, "impresa", self.membro["immissione"], self.membro["prelievo"])
        return premi + self.permanenza_turno_eur

    def livello_che_raggiunge(self, obiettivo_eur: float, livello_max: float) -> float | None:
        """Il più piccolo livello in [0, livello_max] con cui il valore arriva a obiettivo_eur (per bisezione: il
        valore cresce col livello); None se non basta nemmeno livello_max."""
        if self.valore_con(0.0) >= obiettivo_eur:
            return 0.0
        if not self.valore_con(livello_max) >= obiettivo_eur:
            return None
        non_basta, basta = 0.0, livello_max
        for _ in range(PASSI_BISEZIONE):
            livello_di_mezzo = (non_basta + basta) / 2
            if self.valore_con(livello_di_mezzo) >= obiettivo_eur:
                basta = livello_di_mezzo
            else:
                non_basta = livello_di_mezzo
        return basta


def _imprese_da_tenere(membri: list, analisi: Analisi, obs: dict, ctx: dict, concorrenti, margine: float,
                       mesi_turno: float) -> list[_ImpresaDaTenere]:
    """Le imprese con valore in avanti positivo, ognuna con l'obiettivo: `margine` volte il miglior concorrente."""
    imprese = []
    for membro in membri:
        if membro["categoria"] != "impresa":
            continue
        incentivo_eur = _valore_in_avanti(membro, analisi, obs, ctx)
        if incentivo_eur > 0:
            valore_concorrente = _valore_miglior_concorrente(concorrenti, "impresa", membro["immissione"],
                                                             membro["prelievo"], mesi_turno)
            imprese.append(_ImpresaDaTenere(membro, incentivo_eur, margine * valore_concorrente))
    return imprese


class _EsitoLeva(NamedTuple):
    livello: float           # livello che serve alla leva (€/kWh, non ancora arrotondato)
    tenute: int              # imprese che la leva tiene
    gia_ok: int              # imprese a cui il listino di adesso vale già abbastanza
    lasciate: int            # imprese che si lasciano andare


def _livello_di_tenuta(listino: dict, canale: str, fasce: tuple, imprese: list[_ImpresaDaTenere],
                       permanenza_turno_eur: float, listino_max: float, turni_rimasti: int,
                       quota_max_al_membro: float) -> _EsitoLeva:
    """Il livello a cui portare la leva perché tenga tutte le imprese che conviene tenere: il più alto fra quelli
    che servono a ciascuna. Un'impresa si lascia andare se non basta il massimo del listino o se tenerla fino a
    fine partita costa più di quota_max_al_membro del suo valore in avanti."""
    livello, tenute, lasciate, gia_ok = 0.0, 0, 0, 0
    for impresa in imprese:
        leva = _Leva(listino, canale, fasce, impresa.membro, permanenza_turno_eur)
        if leva.valore_con(0.0) >= impresa.obiettivo_eur:
            gia_ok += 1
            continue
        livello_che_serve = leva.livello_che_raggiunge(impresa.obiettivo_eur, listino_max)
        tetto_al_membro_eur = quota_max_al_membro * impresa.incentivo_eur
        if livello_che_serve is None or leva.valore_con(livello_che_serve) * turni_rimasti > tetto_al_membro_eur:
            lasciate += 1
            continue
        tenute += 1
        livello = max(livello, livello_che_serve)
    return _EsitoLeva(livello, tenute, gia_ok, lasciate)


def _tenuta(listino: dict, analisi: Analisi, obs: dict, membri: list, ctx: dict, cfg: config.Config, concorrenti,
            margine: float, permanenza_eur_mese: float, info: dict, note: dict) -> None:
    """C6: per ogni azienda con valore in avanti positivo il nostro valore (listino più permanenza) arriva a
    `margine` volte il miglior concorrente, entro QUOTA_MAX_AL_MEMBRO del valore in avanti. Prima leva: prelievo
    diurno delle imprese; seconda leva, per le aziende che immettono (industrie e PMI prosumer): immissione delle
    imprese. Oltre il tetto l'azienda si lascia andare (regola 6 della sezione 4)."""
    listino_max = _listino_max(obs)
    fasce_diurne = _fasce_diurne(analisi)
    mesi_turno = analisi.giorni / GIORNI_MESE
    turni_rimasti = max(1, analisi.turni_rimasti)
    quota_max_al_membro = cfg.QUOTA_MAX_AL_MEMBRO
    permanenza_turno_eur = permanenza_eur_mese * mesi_turno
    imprese = _imprese_da_tenere(membri, analisi, obs, ctx, concorrenti, margine, mesi_turno)
    voci_tenuta = info.setdefault("C_tenuta_voci", {})
    esito = {"fasce": list(fasce_diurne), "margine": margine}
    for canale, fasce in (("prelievo", fasce_diurne), ("immissione", tuple(range(FASCE)))):
        esito_leva = _livello_di_tenuta(listino, canale, fasce, imprese, permanenza_turno_eur, listino_max,
                                        turni_rimasti, quota_max_al_membro)
        livello = min(listino_max, math.ceil(esito_leva.livello * VOCI_PER_EURO) / VOCI_PER_EURO)
        if livello > 0:
            for fascia in fasce:
                listino["impresa"][canale][fascia] = max(listino["impresa"][canale][fascia], livello)
                voci_tenuta[f"impresa.{canale}.{fascia}"] = livello
        esito[canale] = {"livello": livello, "tenute": esito_leva.tenute, "gia_ok": esito_leva.gia_ok,
                         "lasciate": esito_leva.lasciate}
    note["tenuta"] = esito


# ------------------------------------------------------------------ C7: retention delle famiglie

class _FamigliaDaDifendere(NamedTuple):
    fattore: float           # di quanto scalare il listino non_impresa perché il nostro valore arrivi all'obiettivo
    margine_eur: float       # margine in avanti della famiglia col listino di adesso


def _famiglie_da_difendere(listino: dict, analisi: Analisi, obs: dict, membri: list, ctx: dict, concorrenti,
                           margine: float, mesi_turno: float, permanenza_turno_eur: float, turni_rimasti: int,
                           quota_max_al_membro: float) -> list[_FamigliaDaDifendere]:
    """Le famiglie libere di andarsene, con margine in avanti positivo, a cui un concorrente offre di più e che
    si possono tenere scalando il listino entro quota_max_al_membro del loro valore in avanti."""
    famiglie = []
    for membro in membri:
        if membro["categoria"] != "non_impresa" or membro["bloccato"]:
            continue
        premi_listino = mercato.valore_listino(listino, "non_impresa", membro["immissione"], membro["prelievo"])
        if premi_listino < VALORE_TRASCURABILE_EUR:
            continue
        incentivo_eur = _valore_in_avanti(membro, analisi, obs, ctx)
        costo_turno = premi_listino + permanenza_turno_eur + mercato.GESTIONE_PER_MEMBRO
        margine_eur = incentivo_eur - costo_turno * turni_rimasti
        if margine_eur <= 0:
            continue
        obiettivo_eur = margine * _valore_miglior_concorrente(concorrenti, "non_impresa", membro["immissione"],
                                                              membro["prelievo"], mesi_turno)
        if premi_listino + permanenza_turno_eur >= obiettivo_eur:
            continue   # il nostro listino vale già abbastanza
        fattore = (obiettivo_eur - permanenza_turno_eur) / premi_listino
        if (fattore * premi_listino + permanenza_turno_eur) * turni_rimasti > quota_max_al_membro * incentivo_eur:
            continue   # tenerla costerebbe troppo
        famiglie.append(_FamigliaDaDifendere(fattore, margine_eur))
    return famiglie


def _fattore_che_conviene(famiglie: list[_FamigliaDaDifendere], costo_listino_turno: float,
                          turni_rimasti: int) -> float:
    """Fra i fattori che servono alle singole famiglie, quello col guadagno atteso più alto: margini delle
    famiglie tenute (per la probabilità di perderle) meno il costo in più del listino fino a fine partita.
    1 se nessuno conviene."""
    fattore_migliore, guadagno_migliore = 1.0, 0.0
    for fattore, _ in sorted(famiglie):
        margini_salvati = sum(P_USCITA * margine_eur for fattore_che_serve, margine_eur in famiglie
                              if fattore_che_serve <= fattore)
        guadagno = margini_salvati - (fattore - 1) * costo_listino_turno * turni_rimasti
        if guadagno > guadagno_migliore:
            fattore_migliore, guadagno_migliore = fattore, guadagno
    return fattore_migliore


def _retention(listino: dict, analisi: Analisi, obs: dict, membri: list, ctx: dict, cfg: config.Config, concorrenti,
               margine: float, permanenza_eur_mese: float, note: dict) -> None:
    """C7 per le famiglie libere con margine in avanti positivo: scala il listino non_impresa se conviene."""
    listino_max = _listino_max(obs)
    mesi_turno = analisi.giorni / GIORNI_MESE
    turni_rimasti = max(1, analisi.turni_rimasti)
    quota_max_al_membro = cfg.QUOTA_MAX_AL_MEMBRO
    permanenza_turno_eur = permanenza_eur_mese * mesi_turno
    famiglie = _famiglie_da_difendere(listino, analisi, obs, membri, ctx, concorrenti, margine, mesi_turno,
                                      permanenza_turno_eur, turni_rimasti, quota_max_al_membro)
    if not famiglie:
        return
    costo_listino_turno = sum(
        mercato.valore_listino(listino, "non_impresa", membro["immissione"], membro["prelievo"])
        for membro in membri if membro["categoria"] == "non_impresa")
    fattore = _fattore_che_conviene(famiglie, costo_listino_turno, turni_rimasti)
    if fattore > 1.0:
        for canale in CANALI:
            listino["non_impresa"][canale] = [round(min(listino_max, voce * fattore), DECIMALI_LISTINO)
                                              for voce in listino["non_impresa"][canale]]
    note["retention"] = {"fattore": round(fattore, 3), "candidati": len(famiglie)}


def obiettivo(listino: dict, analisi: Analisi, obs: dict, membri: list, par: dict, ctx: dict, info: dict) -> None:
    """Prima dei tetti: partenza sostenibile (C5) fino all'apertura, poi tenuta imprese (C6) e retention (C7).
    Modifica `listino` sul posto e annota in info["C"] cosa ha fatto; un errore finisce in info["C"]["errore"]."""
    note = info.setdefault("C", {})
    try:
        cfg = config.da_contesto(ctx)
        mercato_aperto = aperto(obs, ctx)
        livello = _semaforo(ctx)
        note.update({"aperto": mercato_aperto, "semaforo": livello})
        if not mercato_aperto:
            # C5: partenza sostenibile; la tenuta sotto resta, così all'apertura il listino è già pronto
            _partenza(listino, analisi, obs, membri, note, cfg)
        if livello == "rosso":
            return
        concorrenti = _concorrenti(obs, ctx)
        margine = _margine(ctx, cfg)
        permanenza_eur_mese = numero(come_dict(par).get("permanenza_eur_mese"), 0, PERMANENZA_MAX_EUR_MESE)
        _tenuta(listino, analisi, obs, membri, ctx, cfg, concorrenti, margine, permanenza_eur_mese, info, note)
        if livello == "verde" and mercato_aperto:
            _retention(listino, analisi, obs, membri, ctx, cfg, concorrenti, margine, permanenza_eur_mese, note)
    except Exception as e:  # noqa: BLE001  (il listino non deve mai far perdere il turno)
        note["errore"] = repr(e)[:200]


# ------------------------------------------------------------------ C3: limite di variazione per voce

@dataclasses.dataclass(frozen=True)
class _RegoleVariazione:
    """Di quanto una voce può muoversi in questo turno rispetto al listino in vigore."""
    livello_semaforo: str
    mercato_aperto: bool      # prima dell'apertura sono ammessi solo aumenti
    rosso_libero: bool        # primo turno di un episodio di rosso: un taglio senza limite
    aumento_max: float        # frazione: 0,30 = +30%
    calo_max: float           # frazione: 0,15 = −15%
    listino_max: float        # €/kWh


def _voce_entro_i_limiti(proposta: float, attuale: float, tenuta: float, regole: _RegoleVariazione) -> float:
    """La voce proposta riportata dentro i limiti di variazione rispetto a quella attuale (tutto in €/kWh).
    `tenuta` è il livello di tenuta della voce (0 se non c'è): fa da pavimento e può superare l'aumento massimo."""
    # massimo: da zero è ammesso un primo valore, altrimenti l'aumento massimo; la tenuta può andare oltre
    massimo = proposta if attuale <= EPS else attuale * (1 + regole.aumento_max)
    massimo = max(massimo, tenuta)
    if regole.livello_semaforo in ("giallo", "arancione"):
        massimo = max(attuale, tenuta)        # solo la tenuta sale
    elif regole.livello_semaforo == "rosso":
        massimo = attuale                     # nessun aumento
    # minimo: il calo massimo (per eccesso al quarto decimale) a mercato aperto, nessun calo prima
    if regole.mercato_aperto:
        minimo = math.ceil(attuale * (1 - regole.calo_max) * VOCI_PER_EURO - 1e-6) / VOCI_PER_EURO
    else:
        minimo = attuale
    if regole.rosso_libero:
        minimo = 0.0
    if tenuta > 0 and regole.livello_semaforo != "rosso":
        minimo = max(minimo, min(tenuta, massimo))
    voce = min(max(proposta, min(minimo, massimo)), massimo)
    return round(min(max(voce, 0.0), regole.listino_max), DECIMALI_LISTINO)


def limita_variazione(listino: dict, obs: dict, ctx: dict, info: dict) -> None:
    """Dopo i tetti: ogni voce fra −CALO_MAX_VOCE e +AUMENTO_MAX_VOCE del listino attuale (C3).
    Modifica `listino` sul posto; il pavimento di tenuta di ogni voce si legge da info["C_tenuta_voci"] e il
    resoconto va in info["C"]["limite_voci"] (un errore in info["C"]["errore_limite"])."""
    note = info.setdefault("C", {})
    try:
        cfg = config.da_contesto(ctx)
        memoria = _stato(ctx)
        tick = _tick(obs)
        listino_max = _listino_max(obs)
        listino_attuale = _listino_attuale(obs, listino_max)
        mercato_aperto = aperto(obs, ctx)
        livello = _semaforo(ctx)
        livelli_per_turno = memoria.setdefault("C_livelli", {})
        livelli_per_turno[tick] = livello
        rosso_libero = livello == "rosso" and livelli_per_turno.get(tick - 1) != "rosso"
        regole = _RegoleVariazione(livello, mercato_aperto, rosso_libero, cfg.AUMENTO_MAX_VOCE, cfg.CALO_MAX_VOCE,
                                   listino_max)
        voci_tenuta = come_dict(info.get("C_tenuta_voci"))
        corrette = 0
        for categoria in CATEGORIE:
            for canale in CANALI:
                voci_limitate = []
                for fascia in range(FASCE):
                    proposta = numero(listino[categoria][canale][fascia], 0, listino_max)
                    attuale = listino_attuale[categoria][canale][fascia]
                    tenuta = numero(voci_tenuta.get(f"{categoria}.{canale}.{fascia}"), 0, listino_max)
                    voce = _voce_entro_i_limiti(proposta, attuale, tenuta, regole)
                    corrette += abs(voce - proposta) > TOLLERANZA_VOCE
                    voci_limitate.append(voce)
                listino[categoria][canale] = voci_limitate
        note["limite_voci"] = {"corrette": corrette, "solo_aumenti": not mercato_aperto, "rosso_libero": rosso_libero}
    except Exception as e:  # noqa: BLE001
        note["errore_limite"] = repr(e)[:200]


# ------------------------------------------------------------------ valori marginali per il listino

def marginali_listino(analisi: Analisi, membri: list, ctx: dict) -> Analisi:
    """Valori marginali per il listino: scenari meteo (USA_METEO) e media mobile su 2 turni (USA_APERTURA).
    Ritorna una copia dell'analisi con marginale_immissione e marginale_prelievo cambiati (l'originale resta
    intatto per offerte e tetti); in caso di errore ritorna l'analisi com'è."""
    try:
        cfg = config.da_contesto(ctx)
        marginale_immissione = list(analisi.marginale_immissione)
        marginale_prelievo = list(analisi.marginale_prelievo)
        if cfg.USA_METEO:
            from cer.osservazione import meteo
            p_maltempo = numero(come_dict(come_dict(ctx).get("meteo")).get("p_maltempo"), 0, P_MALTEMPO_MAX,
                                cfg.P_MALTEMPO)
            marginale_immissione, marginale_prelievo = meteo.marginali(analisi, membri, p_maltempo)
        if cfg.USA_APERTURA:
            marginali_per_turno = _stato(ctx).setdefault("C_marg", {})
            con_misure = analisi.ore_osservate > 0
            marginali_per_turno[analisi.tick] = (marginale_immissione, marginale_prelievo) if con_misure else None
            turno_prima = marginali_per_turno.get(analisi.tick - 1)
            if turno_prima and analisi.ore_osservate > 0:
                marginale_immissione = [(oggi + ieri) / 2 for oggi, ieri in zip(marginale_immissione, turno_prima[0])]
                marginale_prelievo = [(oggi + ieri) / 2 for oggi, ieri in zip(marginale_prelievo, turno_prima[1])]
        return dataclasses.replace(analisi, marginale_immissione=marginale_immissione,
                                   marginale_prelievo=marginale_prelievo)
    except Exception:  # noqa: BLE001
        return analisi
