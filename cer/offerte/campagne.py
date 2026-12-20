"""Pacchetto D: campagne in sonda, scalate sulla conversione misurata (piano, D8-D9). Versione minima.

- Tipi solo da limits.tipi_candidato. Dal secondo turno (tick >= 1).
- Sonda: 2 tipi (quelli con più valore in avanti fra i liberi visibili), 40 contatti, puntata al minimo più il
  20% dell'intervallo.
- Misura: ingressi del tipo senza offerta nostra e senza CER di provenienza (last_tick.entrati, da == None)
  nel turno dopo la campagna, meno la media degli ingressi spontanei dei turni senza campagna di quel tipo.
  Costo per ingresso < 20 € + 30% del valore in avanti tipico: contatti raddoppiati; fino al doppio della
  soglia: dimezzati; oltre: tipo spento. Senza informazione si resta alla sonda.
- Guardrail: una per tipo, somma contatti entro max_contatti, spesa (contatti × puntata) entro
  CAMPAGNE_QUOTA_SPENDIBILE del budget, mai con cer.missed_ticks > 0, ferme con semaforo giallo o peggio,
  spente per tutta la partita dopo un rifiuto (segna_ack(ctx, False) o errori in last_tick dopo un invio).
Nessun testo libero viene letto (di last_tick.errori si guarda solo se è vuoto). Mai eccezioni.

Memoria fra un turno e l'altro in ctx["stato"]["D_camp"]:
    "inviate"       turno (testo) -> campagne mandate in quel turno
    "contatti"      tipo -> contatti da usare alla prossima campagna di quel tipo
    "spenti"        tipi che non rendono, spenti per il resto della partita
    "spento_tutto"  vero dopo un rifiuto: niente più campagne
    "spontanei"     tipo -> ingressi spontanei degli ultimi turni senza campagna di quel tipo
    "misurato"      ultimo turno in cui la misura è stata fatta (una sola volta per turno)
"""
from __future__ import annotations

import logging

from cer.comuni import come_dict, come_lista, numero
from cer.offerte import valore

log = logging.getLogger("campagne")

CONTATTI_SONDA = 40            # contatti della prima campagna di un tipo
TIPI_SONDA = 2                 # quanti tipi si provano insieme
CONTATTI_MIN = 10              # sotto questi contatti la campagna non parte
PUNTATA_FRAZIONE = 0.2         # puntata = minimo + questa frazione dell'intervallo fra minimo e massimo
SOGLIA_FISSA_EUR = 20.0        # costo per ingresso accettabile: parte fissa (€)...
SOGLIA_QUOTA_VALORE = 0.3      # ...più questa quota del valore in avanti tipico del tipo
PRUDENZA_PIANO_B = 0.5         # col segnale "prudenza" la spesa massima si dimezza
QUOTA_SPENDIBILE_DI_RISERVA = 0.10   # quota del budget se la config non porta CAMPAGNE_QUOTA_SPENDIBILE
MULTIPLO_SOGLIA_SPEGNE = 2     # oltre questo multiplo della soglia di costo per ingresso il tipo si spegne
FATTORE_SCALA_CONTATTI = 2     # i contatti si raddoppiano o si dimezzano
TURNI_SPONTANEI_IN_MEDIA = 6   # ingressi spontanei ricordati per tipo (media mobile)
TURNI_MEMORIA_INVIATE = 3      # le campagne inviate si ricordano per questi turni
LIVELLI_CHE_FERMANO = ("giallo", "arancione", "rosso")   # semaforo di cassa con cui non si fanno campagne
_memoria_locale: dict = {}     # memoria se ctx non porta "stato"


def _memoria(ctx: dict) -> dict:
    """La memoria delle campagne (vedi il docstring del modulo), creata vuota la prima volta."""
    stato_partita = ctx.get("stato") if isinstance(ctx, dict) else None
    stato_partita = stato_partita if isinstance(stato_partita, dict) else _memoria_locale
    return stato_partita.setdefault("D_camp", {"inviate": {}, "contatti": {}, "spenti": [], "spento_tutto": False,
                                               "spontanei": {}, "misurato": None})


def _limite(obs: dict, ctx: dict, chiave: str, default):
    """Un limite della partita: prima da ctx["limiti"] (uniti a match_start), poi da obs["limits"]."""
    limite_letto = come_dict(come_dict(ctx).get("limiti")).get(chiave)
    if limite_letto is None:
        limite_letto = come_dict(obs.get("limits")).get(chiave)
    return default if limite_letto is None else limite_letto


def _contesto_valore(obs: dict, ctx: dict) -> dict:
    """Il poco che serve a valore.tipico per contare il valore in avanti dal turno corrente."""
    return {"match_start": ctx.get("match_start"), "tick_start": obs.get("tick_start"),
            "tick": obs.get("tick"), "n_ticks": obs.get("n_ticks"),
            "tick_days": come_dict(obs.get("forecast")).get("giorni")}


def _valore_tipico_eur(tipo: str, obs: dict, ctx: dict) -> float:
    """Incentivo lordo (€) che un membro tipico del tipo porta da questo turno a fine partita."""
    return valore.tipico(tipo, _contesto_valore(obs, ctx), obs.get("tick_start"))["incentivo_eur"]


def segna_ack(ctx: dict, accettato: bool) -> None:
    """Da chiamare (agente.py) con l'esito dell'ack se la decisione conteneva campagne: un rifiuto le spegne."""
    try:
        if not accettato:
            _memoria(ctx)["spento_tutto"] = True
    except Exception:  # noqa: BLE001
        pass


def decidi(obs: dict, ctx: dict, budget: float) -> list[dict]:
    """Lista di campagne {"tipo", "contatti", "puntata_eur"} entro i guardrail (D9); budget in €.
    Lista vuota se non si possono fare campagne o in caso di errore."""
    try:
        return _decidi(come_dict(obs), ctx if isinstance(ctx, dict) else {}, budget)
    except Exception:  # noqa: BLE001
        log.exception("campagne.decidi fallito")
        return []


# ------------------------------------------------------------------ misura delle campagne del turno prima

def _ingressi_spontanei(obs: dict, ctx: dict, tick: int, tipi: set) -> dict:
    """tipo -> membri entrati nel turno prima da soli: senza CER di provenienza, senza un'offerta nostra del
    turno prima e senza bonus. Sono gli ingressi che una campagna può aver portato."""
    cer = come_dict(obs.get("cer"))
    ultimo_turno = come_dict(cer.get("last_tick"))
    tipo_del_membro = {membro.get("id"): membro.get("type")
                       for membro in come_lista(cer.get("members")) if isinstance(membro, dict)}
    offerte_per_turno = come_dict(come_dict(ctx.get("stato")).get("D_offerte"))
    offerte_turno_prima = set(come_dict(offerte_per_turno.get(str(tick - 1))))
    spontanei: dict = {}
    for entrato in come_lista(ultimo_turno.get("entrati")):
        entrato = come_dict(entrato)
        if entrato.get("da") is not None:
            continue   # arriva da un'altra CER
        if entrato.get("id") in offerte_turno_prima or numero(entrato.get("bonus_eur")) > 0:
            continue   # l'ha portato una nostra offerta
        tipo = tipo_del_membro.get(entrato.get("id"))
        if tipo in tipi:
            spontanei[tipo] = spontanei.get(tipo, 0) + 1
    return spontanei


def _adatta_contatti(memoria: dict, tipo: str, contatti_usati: int, costo_per_ingresso: float,
                     soglia_eur: float) -> None:
    """Scala la prossima campagna del tipo sul costo per ingresso misurato: sotto la soglia contatti raddoppiati,
    fino al doppio della soglia dimezzati (spento se scende sotto CONTATTI_MIN), oltre il tipo si spegne."""
    contatti = memoria["contatti"].get(tipo, contatti_usati)
    if costo_per_ingresso < soglia_eur:
        memoria["contatti"][tipo] = contatti * FATTORE_SCALA_CONTATTI
    elif costo_per_ingresso < MULTIPLO_SOGLIA_SPEGNE * soglia_eur:
        nuovo = contatti // FATTORE_SCALA_CONTATTI
        if nuovo < CONTATTI_MIN:
            memoria["contatti"].pop(tipo, None)
            if tipo not in memoria["spenti"]:
                memoria["spenti"].append(tipo)
        else:
            memoria["contatti"][tipo] = nuovo
    else:
        memoria["contatti"].pop(tipo, None)
        if tipo not in memoria["spenti"]:
            memoria["spenti"].append(tipo)


def _misura(obs: dict, memoria: dict, tick: int, tipi: set, ctx: dict) -> None:
    """Una volta per turno: ingressi spontanei per tipo e scala delle campagne del turno prima."""
    if memoria.get("misurato") == tick:
        return
    memoria["misurato"] = tick
    ultimo_turno = come_dict(come_dict(obs.get("cer")).get("last_tick"))
    spontanei = _ingressi_spontanei(obs, ctx, tick, tipi)
    campagne_turno_prima = memoria["inviate"].get(str(tick - 1)) or []
    if campagne_turno_prima and come_lista(ultimo_turno.get("errori")):
        memoria["spento_tutto"] = True   # rifiuto o errore dopo un invio: prudenza, spente per tutta la partita
        return
    campagna_per_tipo = {campagna["tipo"]: campagna for campagna in campagne_turno_prima}

    # i tipi senza campagna nel turno prima danno la misura degli ingressi spontanei "di fondo"
    for tipo in tipi:
        storico_spontanei = memoria["spontanei"].setdefault(tipo, [])
        if tipo not in campagna_per_tipo:
            storico_spontanei.append(spontanei.get(tipo, 0))
            del storico_spontanei[:-TURNI_SPONTANEI_IN_MEDIA]

    # i tipi con campagna: ingressi in più rispetto al fondo, e quanto è costato ognuno
    eseguite = {come_dict(x).get("tipo") for x in come_lista(ultimo_turno.get("campagne")) if isinstance(x, dict)}
    for tipo, campagna in campagna_per_tipo.items():
        if tipo not in eseguite:
            continue   # nessuna conferma per questo tipo nel turno prima: si resta alla sonda
        storico_spontanei = memoria["spontanei"].get(tipo, [])
        ingressi_di_fondo = sum(storico_spontanei) / max(len(storico_spontanei), 1)
        ingressi_in_piu = spontanei.get(tipo, 0) - ingressi_di_fondo
        costo_eur = campagna["contatti"] * campagna["puntata_eur"]
        soglia_eur = SOGLIA_FISSA_EUR + SOGLIA_QUOTA_VALORE * _valore_tipico_eur(tipo, obs, ctx)
        costo_per_ingresso = costo_eur / ingressi_in_piu if ingressi_in_piu > 0 else float("inf")
        _adatta_contatti(memoria, tipo, campagna["contatti"], costo_per_ingresso, soglia_eur)


# ------------------------------------------------------------------ decisione del turno

def _apri_turno_in_memoria(memoria: dict, tick: int) -> None:
    """Segna il turno come senza campagne (finché non se ne decide una) e dimentica i turni troppo vecchi."""
    memoria["inviate"][str(tick)] = []
    for turno in [turno for turno in memoria["inviate"] if int(turno) < tick - TURNI_MEMORIA_INVIATE]:
        del memoria["inviate"][turno]


def _campagne_ferme(obs: dict, ctx: dict, memoria: dict, tick: int) -> bool:
    """Vero se in questo turno non si fanno campagne: primo turno, rifiuto passato, turni saltati dalla nostra CER
    o semaforo di cassa giallo o peggio."""
    cer = come_dict(obs.get("cer"))
    livello_semaforo = come_dict(ctx.get("semaforo")).get("livello")
    return (tick < 1 or memoria["spento_tutto"] or numero(cer.get("missed_ticks")) > 0
            or livello_semaforo in LIVELLI_CHE_FERMANO)


def _puntata_eur(obs: dict, ctx: dict) -> float:
    """Puntata per contatto: il minimo ammesso più PUNTATA_FRAZIONE dell'intervallo fino al massimo."""
    puntata_min = numero(_limite(obs, ctx, "puntata_min_eur", 0.0))
    puntata_max = max(numero(_limite(obs, ctx, "puntata_max_eur", 0.0)), puntata_min)
    return round(puntata_min + PUNTATA_FRAZIONE * (puntata_max - puntata_min), 2)


def _spesa_massima_eur(ctx: dict, budget: float) -> float:
    """Quanto del budget può andare in campagne: la quota della config, dimezzata col segnale "prudenza"."""
    cfg = ctx.get("cfg")
    quota_del_budget = getattr(cfg, "CAMPAGNE_QUOTA_SPENDIBILE", QUOTA_SPENDIBILE_DI_RISERVA)
    spesa_max = max(0.0, numero(budget)) * quota_del_budget
    piano_b = [segnale for segnale in come_lista(come_dict(ctx.get("segnali")).get("piano_b"))
               if isinstance(segnale, str)]
    if "prudenza" in piano_b:
        spesa_max *= PRUDENZA_PIANO_B
    return spesa_max


def _liberi_per_tipo(obs: dict, tipi: set) -> dict:
    """tipo -> candidati visibili di quel tipo che non stanno in nessuna CER."""
    liberi: dict = {}
    for candidato in come_lista(come_dict(obs.get("market")).get("candidates")):
        candidato = come_dict(candidato)
        if candidato.get("type") in tipi and not candidato.get("cer_attuale"):
            liberi[candidato["type"]] = liberi.get(candidato["type"], 0) + 1
    return liberi


def _tipi_da_contattare(obs: dict, ctx: dict, memoria: dict, tipi_ammessi: list[str], tipi: set) -> list[str]:
    """Tipi a cui mandare una campagna, in ordine: prima quelli già in corso, poi i nuovi fino a TIPI_SONDA in
    tutto. Dentro ogni gruppo vince chi vale di più: liberi visibili del tipo × valore in avanti tipico."""
    liberi = _liberi_per_tipo(obs, tipi)
    valore_tipico = {tipo: _valore_tipico_eur(tipo, obs, ctx) for tipo in tipi_ammessi}

    def dal_piu_prezioso(tipo: str) -> tuple:
        return -(1 + liberi.get(tipo, 0)) * valore_tipico.get(tipo, 0.0), tipo

    in_ordine = sorted((tipo for tipo in tipi_ammessi if tipo not in memoria["spenti"]), key=dal_piu_prezioso)
    gia_in_corso = [tipo for tipo in in_ordine if tipo in memoria["contatti"]]
    mai_provati = [tipo for tipo in in_ordine if tipo not in memoria["contatti"]]
    return (gia_in_corso + mai_provati)[:max(TIPI_SONDA, len(gia_in_corso))]


def _campagne_entro_i_limiti(memoria: dict, tipi_scelti: list[str], max_contatti: int, puntata_eur: float,
                             spesa_max_eur: float) -> list[dict]:
    """Una campagna per tipo, nell'ordine dato, finché restano contatti e spesa: ci si ferma al primo tipo che
    non arriva a CONTATTI_MIN."""
    campagne, contatti_usati, spesa_eur = [], 0, 0.0
    for tipo in tipi_scelti:
        target = int(memoria["contatti"].get(tipo, CONTATTI_SONDA))
        cap_ora = min(max_contatti - contatti_usati,
                      int((spesa_max_eur - spesa_eur) / puntata_eur) if puntata_eur > 0 else 0)
        if cap_ora < CONTATTI_MIN:
            break
        contatti = min(target, cap_ora)
        if contatti < CONTATTI_MIN:
            continue
        campagne.append({"tipo": tipo, "contatti": contatti, "puntata_eur": puntata_eur})
        contatti_usati += contatti
        spesa_eur += contatti * puntata_eur
    return campagne


def _decidi(obs: dict, ctx: dict, budget: float) -> list[dict]:
    tick = int(numero(obs.get("tick")))
    tipi_ammessi = [tipo for tipo in come_lista(_limite(obs, ctx, "tipi_candidato", [])) if isinstance(tipo, str)]
    tipi = set(tipi_ammessi)
    memoria = _memoria(ctx)
    if not tipi:
        return []
    _misura(obs, memoria, tick, tipi, ctx)
    _apri_turno_in_memoria(memoria, tick)
    if _campagne_ferme(obs, ctx, memoria, tick):
        return []
    max_contatti = int(numero(_limite(obs, ctx, "max_contatti", 0)))
    puntata_eur = _puntata_eur(obs, ctx)
    if max_contatti < 1 or puntata_eur <= 0:
        return []
    spesa_max_eur = _spesa_massima_eur(ctx, budget)
    tipi_scelti = _tipi_da_contattare(obs, ctx, memoria, tipi_ammessi, tipi)
    campagne = _campagne_entro_i_limiti(memoria, tipi_scelti, max_contatti, puntata_eur, spesa_max_eur)
    memoria["inviate"][str(tick)] = [dict(campagna) for campagna in campagne]
    return campagne
