"""Pacchetto C (C1, C2): riconoscimento del maltempo e valori marginali a scenari.

Riconoscimento (riconosci, con USA_METEO):
- indice solare previsto del turno (forecast.indice_solare, ore valide fra 0 e 2) diviso per una forma stagionale
  per giorno dell'anno (radiazione extra-atmosferica alla potenza FORMA_ESPONENTE: d'inverno il cielo è anche
  meno limpido). Il rapporto r non dipende più dalla stagione e la norma è il suo livello tipico;
- norma = mediana degli ultimi NORMA_TURNI rapporti dei turni precedenti, ognuno tagliato fra NORMA_TAGLIO_BASSO e
  NORMA_TAGLIO_ALTO volte la norma del suo turno: un turno anomalo sposta poco la curva, una stagione che cambia la
  sposta un po' alla volta. Curva salvata in ctx["stato"]["C_meteo"], per turno (rifare lo stesso turno non la
  sposta due volte);
- fattore = r / norma; maltempo se fattore < SOGLIA_MALTEMPO, o con un evento di maltempo annunciato che copre il
  turno e fattore < SOGLIA_EVENTO;
- p_maltempo = P_MALTEMPO, P_MALTEMPO_EVENTO con un evento annunciato o dopo due cali non annunciati negli ultimi
  CALI_FINESTRA turni;
- controllo a posteriori: immissione reale per kWp e per unità di sole (serie del turno chiuso sul sole previsto
  allora) contro la sua mediana in partita. Una resa sotto SOGLIA_MALTEMPO volte la mediana conta come calo non
  annunciato del turno prima.
Degli eventi si leggono solo i campi strutturati (tipo, dal, al): se un evento non è un dict conta solo la sua
presenza. Mai testo libero (nota, avvisi, motivo).

Valori marginali a scenari (marginali, usato da strategia.costruisci_listino con USA_METEO): i marginali di
immissione e di prelievo ricalcolati sulle serie orarie del turno chiuso in quattro scenari e mediati coi pesi:
previsione (il resto), maltempo (immissione × 0,4, peso p_maltempo), sereno (immissione × 1,2, peso 10%), consumi
delle imprese × 0,7 (peso 10%). La riserva meteo (C9) è nel semaforo di B: qui non si duplica.
"""
from __future__ import annotations

import math
import statistics
from dataclasses import dataclass
from datetime import date, timedelta

from cer.comuni import FASCE, come_dict, come_lista, data, numero
from cer.osservazione.analisi import KWP_MAX_TIPO, profilo_membro

ORE_GIORNO = 24
GIORNI_ANNO = 365

# Forma stagionale: radiazione extra-atmosferica giornaliera (formule astronomiche standard, FAO-56).
FORMA_ESPONENTE = 1.3          # forma stagionale = radiazione extra-atmosferica ** esponente
LATITUDINE = 42.0              # gradi: solo la forma della curva, il livello si misura in partita
DECLINAZIONE_AMPIEZZA_RAD = 0.409   # ampiezza della declinazione solare nell'anno
DECLINAZIONE_FASE_RAD = 1.39        # sfasamento della declinazione rispetto all'inizio dell'anno
DISTANZA_SOLE_AMPIEZZA = 0.033      # variazione relativa della distanza Terra-Sole nell'anno
RADIAZIONE_MIN = 0.05          # pavimento della radiazione (unità arbitrarie) prima dell'esponente
GIORNO_ANNO_DI_RIPIEGO = 172   # 21 giugno: il giorno dell'anno usato quando manca la data del turno

# Riconoscimento del maltempo.
NORMA_TURNI = 5                # la norma è la mediana degli ultimi tanti rapporti
NORMA_TAGLIO_BASSO, NORMA_TAGLIO_ALTO = 0.80, 1.25   # un rapporto entra nella norma tagliato fra questi multipli
SOGLIA_MALTEMPO = 0.75         # maltempo sotto questo fattore (e calo a posteriori sotto questa resa relativa)
SOGLIA_EVENTO = 1.0            # con un evento di maltempo annunciato basta un fattore sotto questo
CALI_FINESTRA = 4              # turni recenti in cui si contano i cali non annunciati
CALI_PER_ALLERTA = 2           # da tanti cali non annunciati in su vale la probabilità "con evento"
ORE_MIN_GIORNO = 12            # un giorno con meno ore valide non entra nel conto
INDICE_SOLARE_MAX = 2          # un'ora con un indice più alto non è valida
TIPO_EVENTO_MAX_CARATTERI = 40   # un "tipo" più lungo non si legge: vale come tipo ignoto
TICK_MAX = 10_000
P_MALTEMPO_DEFAULT = 0.25      # peso dello scenario di maltempo se la config non lo dà (cfg.P_MALTEMPO)
P_MALTEMPO_EVENTO_DEFAULT = 0.40   # lo stesso, con evento annunciato o cali ripetuti (cfg.P_MALTEMPO_EVENTO)

# Controllo a posteriori sulla resa degli impianti.
SOLE_MIN_PER_RESA = 1          # con un sole previsto così basso la resa non si misura
KWP_MAX_DEFAULT = 1000.0       # tetto ai kWp dichiarati per un tipo che analisi.KWP_MAX_TIPO non conosce
KWP_MIN_PER_RESA = 5           # sotto questi kWp totali misurati la resa non è significativa
RESE_MIN_PER_CONFRONTO = 3     # rese in memoria che servono per confrontare quella del turno con la mediana

# scenari dei valori marginali (piano, C2)
SCENARIO_MALTEMPO_IMM = 0.4                        # immissione nello scenario di maltempo
SCENARIO_SERENO_IMM, P_SERENO = 1.2, 0.10          # immissione nello scenario sereno e suo peso
SCENARIO_CONSUMI_IMPRESE, P_CONSUMI = 0.7, 0.10    # prelievo delle imprese nello scenario "consumi" e suo peso
P_MALTEMPO_MAX = 0.6           # peso massimo dello scenario di maltempo
PESO_MINIMO_ORA_KWH = 0.01     # come in analisi.analizza: un minimo per ora, così anche le ore quasi vuote contano

PAROLE_MALTEMPO = ("maltempo", "pioggia", "nuvol", "temporal", "neve", "nebbia", "grandin", "coperto", "perturb")
PAROLE_SOLE = ("calore", "caldo", "sereno", "soleggiato", "anticiclone")

# memoria usata quando il contesto non ha uno "stato" (chiamate isolate)
_stato_locale: dict = {}


def _memoria_meteo(ctx: dict | None) -> dict:
    """La memoria del meteo fra un turno e l'altro, in ctx["stato"]["C_meteo"] (creata se manca):
    {"turni": tick -> appunti del turno (vedi riconosci), "resa": tick -> resa a posteriori}."""
    stato = (ctx or {}).get("stato") if isinstance(ctx, dict) else None
    if not isinstance(stato, dict):
        stato = _stato_locale
    memoria = stato.get("C_meteo")
    if not isinstance(memoria, dict):
        memoria = stato["C_meteo"] = {"turni": {}, "resa": {}}
    return memoria


def _probabilita_da_config(ctx, nome: str, default: float) -> float:
    """Il valore cfg.<nome> della config del contesto, fra 0 e 1; default se manca o non è un numero."""
    cfg = (ctx or {}).get("cfg") if isinstance(ctx, dict) else None
    return numero(getattr(cfg, nome, default), 0.0, 1.0, default)


def forma(giorno_anno: int) -> float:
    """Forma stagionale per giorno dell'anno (radiazione extra-atmosferica giornaliera, unità arbitrarie)."""
    latitudine = math.radians(LATITUDINE)
    angolo_anno = 2 * math.pi * giorno_anno / GIORNI_ANNO
    declinazione = DECLINAZIONE_AMPIEZZA_RAD * math.sin(angolo_anno - DECLINAZIONE_FASE_RAD)
    angolo_tramonto = math.acos(max(-1.0, min(1.0, -math.tan(latitudine) * math.tan(declinazione))))
    distanza_sole = 1 + DISTANZA_SOLE_AMPIEZZA * math.cos(angolo_anno)
    radiazione = distanza_sole * (angolo_tramonto * math.sin(latitudine) * math.sin(declinazione)
                                  + math.cos(latitudine) * math.cos(declinazione) * math.sin(angolo_tramonto))
    return max(radiazione, RADIAZIONE_MIN) ** FORMA_ESPONENTE


def _indice_valido(valore) -> float | None:
    """Indice solare di un'ora come numero fra 0 e INDICE_SOLARE_MAX (accetta '0,8'); None se non è valido."""
    if isinstance(valore, bool) or valore is None:
        return None
    if isinstance(valore, str):
        try:
            valore = float(valore.strip().replace(",", "."))
        except ValueError:
            return None
    if not isinstance(valore, (int, float)) or not math.isfinite(valore):
        return None
    if valore < 0 or valore > INDICE_SOLARE_MAX:
        return None
    return float(valore)


def sole_del_turno(obs: dict) -> tuple[float, float, int]:
    """(somma dell'indice sui giorni validi, somma della forma stagionale sugli stessi giorni, giorni validi).
    Un giorno con ore mancanti vale la media delle ore valide per 24."""
    previsione = come_dict(obs.get("forecast"))
    primo_giorno = data(previsione.get("primo_giorno")) or data(obs.get("tick_start"))
    somma_indice, somma_forma, giorni_validi = 0.0, 0.0, 0
    for posizione, ore_del_giorno in enumerate(come_lista(previsione.get("indice_solare"))):
        indici = (_indice_valido(valore) for valore in come_lista(ore_del_giorno)[:ORE_GIORNO])
        ore_valide = [indice for indice in indici if indice is not None]
        if len(ore_valide) < ORE_MIN_GIORNO:
            continue
        somma_indice += sum(ore_valide) * ORE_GIORNO / len(ore_valide)
        if primo_giorno:
            giorno_anno = (primo_giorno + timedelta(days=posizione)).timetuple().tm_yday
        else:
            giorno_anno = GIORNO_ANNO_DI_RIPIEGO
        somma_forma += forma(giorno_anno)
        giorni_validi += 1
    return somma_indice, somma_forma, giorni_validi


@dataclass
class _EventiAnnunciati:
    """Cosa dicono gli eventi meteo annunciati per il turno."""
    maltempo: bool = False        # c'è un evento di maltempo che copre il turno
    tipo_ignoto: bool = False     # c'è un evento di tipo ignoto che copre il turno, o uno che non è un dict
    quanti: int = 0               # eventi annunciati in tutto


def _copre_il_turno(evento: dict, inizio: date | None, fine: date | None) -> bool:
    """Falso solo se l'evento finisce prima del turno o comincia dopo; con date mancanti si assume che lo copra."""
    dal, al = data(evento.get("dal")), data(evento.get("al"))
    return not (inizio and fine and ((al and al < inizio) or (dal and dal > fine)))


def _tipo_evento(evento: dict) -> str:
    """Il campo "tipo" in minuscolo; "" se manca, non è testo o supera TIPO_EVENTO_MAX_CARATTERI."""
    tipo = evento.get("tipo")
    if not (isinstance(tipo, str) and len(tipo) <= TIPO_EVENTO_MAX_CARATTERI):
        return ""
    return tipo.lower()


def _eventi_annunciati(obs: dict) -> _EventiAnnunciati:
    """Legge forecast.eventi. Solo campi strutturati."""
    inizio = data(obs.get("tick_start"))
    fine = data(obs.get("tick_end")) or inizio
    eventi = _EventiAnnunciati()
    for evento in come_lista(come_dict(obs.get("forecast")).get("eventi")):
        eventi.quanti += 1
        if not isinstance(evento, dict):
            eventi.tipo_ignoto = True          # testo libero: conta solo la presenza
            continue
        copre = _copre_il_turno(evento, inizio, fine)
        tipo = _tipo_evento(evento)
        if any(parola in tipo for parola in PAROLE_MALTEMPO):
            eventi.maltempo = eventi.maltempo or copre
        elif not any(parola in tipo for parola in PAROLE_SOLE):
            eventi.tipo_ignoto = eventi.tipo_ignoto or copre
    return eventi


def _resa_a_posteriori(obs: dict, sole_previsto: float | None) -> float | None:
    """kWh immessi per kWp e per unità di sole prevista nel turno chiuso (serie last_tick_kwh dei produttori).
    Contano solo gli impianti senza batteria con una serie affidabile; None se non c'è abbastanza da misurare."""
    if not sole_previsto or sole_previsto <= SOLE_MIN_PER_RESA:
        return None
    kwp_totali, immissione_totale_kwh = 0.0, 0.0
    for membro in come_lista(come_dict(obs.get("cer")).get("members")):
        if not isinstance(membro, dict):
            continue
        kwp = numero(membro.get("kwp"), 0, KWP_MAX_TIPO.get(str(membro.get("type")), KWP_MAX_DEFAULT))
        if kwp <= 0 or numero(membro.get("battery_kwh")) > 0:
            continue
        profilo = profilo_membro(membro)
        if profilo is None or not profilo.affidabile:
            continue
        kwp_totali += kwp
        immissione_totale_kwh += sum(immissione for immissione, _ in profilo.serie_oraria)
    if kwp_totali < KWP_MIN_PER_RESA:
        return None
    return immissione_totale_kwh / (kwp_totali * sole_previsto)


def _norma(turni: dict, turni_prima: list[int]) -> float | None:
    """Livello tipico del rapporto indice/forma: mediana degli ultimi NORMA_TURNI rapporti (già tagliati) dei
    turni precedenti; None se non ce ne sono."""
    rapporti = [turni[turno]["r_norma"] for turno in turni_prima if turni[turno].get("r_norma") is not None]
    return statistics.median(rapporti[-NORMA_TURNI:]) if rapporti else None


def _rapporto_per_la_norma(rapporto: float | None, norma: float | None) -> float | None:
    """Il rapporto del turno come entrerà nelle norme future: tagliato fra NORMA_TAGLIO_BASSO e
    NORMA_TAGLIO_ALTO volte la norma di oggi, così un turno anomalo sposta poco la curva."""
    if rapporto is None:
        return None
    if norma is None:
        return rapporto
    return min(max(rapporto, NORMA_TAGLIO_BASSO * norma), NORMA_TAGLIO_ALTO * norma)


def _controllo_a_posteriori(obs: dict, memoria: dict, turno_precedente: int | None
                            ) -> tuple[float | None, float | None]:
    """Controllo sul turno chiuso: (resa misurata, resa relativa alla mediana delle rese in partita).
    Ricorda la resa del turno precedente e, se è sotto SOGLIA_MALTEMPO volte la mediana, lo segna come calo
    non annunciato."""
    turni = memoria["turni"]
    sole_precedente = turni[turno_precedente].get("sole") if turno_precedente is not None else None
    resa = _resa_a_posteriori(obs, sole_precedente)
    if resa is not None and turno_precedente is not None:
        memoria["resa"][turno_precedente] = resa
    ultimo_turno_chiuso = turno_precedente if turno_precedente is not None else -1
    rese = [resa_turno for turno, resa_turno in memoria["resa"].items() if turno <= ultimo_turno_chiuso]
    resa_relativa = None
    if resa is not None and len(rese) >= RESE_MIN_PER_CONFRONTO:
        resa_relativa = resa / statistics.median(rese)
    if resa_relativa is not None and resa_relativa < SOGLIA_MALTEMPO and turno_precedente is not None:
        turni[turno_precedente]["calo_a_posteriori"] = True
    return resa, resa_relativa


def _calo_non_annunciato(appunti_turno: dict) -> bool:
    """Un turno di maltempo che nessun evento annunciava, o un calo visto solo a posteriori sulla resa."""
    return bool((appunti_turno["maltempo"] and not appunti_turno["annunciato"])
                or appunti_turno.get("calo_a_posteriori"))


def _cali_recenti(turni: dict, tick: int) -> int:
    """Cali non annunciati negli ultimi CALI_FINESTRA turni (questo compreso)."""
    recenti = [turno for turno in sorted(turni) if turno <= tick][-CALI_FINESTRA:]
    return sum(1 for turno in recenti if _calo_non_annunciato(turni[turno]))


def riconosci(obs: dict, ctx: dict) -> dict:
    """{"fattore": indice/norma, "maltempo": bool, "p_maltempo": peso dello scenario di maltempo, ...}.
    Mai eccezioni: con dati mancanti fattore 1 e p_maltempo di base.

    Gli altri campi, quando il conto riesce: norma e indice_medio (indice solare per giorno), evento (maltempo
    annunciato sul turno), eventi (quanti), cali_non_annunciati, resa_kwp e resa_relativa (controllo a
    posteriori). Appunti del turno tenuti in memoria (ctx["stato"]["C_meteo"]["turni"][tick]): r (rapporto
    indice/forma), r_norma (lo stesso, tagliato), fattore, maltempo, annunciato, sole, calo_a_posteriori."""
    p_base = _probabilita_da_config(ctx, "P_MALTEMPO", P_MALTEMPO_DEFAULT)
    p_evento = _probabilita_da_config(ctx, "P_MALTEMPO_EVENTO", P_MALTEMPO_EVENTO_DEFAULT)
    esito = {"fattore": 1.0, "maltempo": False, "p_maltempo": p_base}
    try:
        memoria = _memoria_meteo(ctx)
        tick = int(numero(obs.get("tick"), 0, TICK_MAX))
        somma_indice, somma_forma, giorni_validi = sole_del_turno(obs)
        eventi = _eventi_annunciati(obs)
        turni = memoria["turni"]
        turni_prima = sorted(turno for turno in turni if turno < tick)
        rapporto = somma_indice / somma_forma if somma_forma > 0 and giorni_validi > 0 else None

        norma = _norma(turni, turni_prima)
        fattore = rapporto / norma if (rapporto is not None and norma and norma > 0) else 1.0
        maltempo = fattore < SOGLIA_MALTEMPO or (eventi.maltempo and fattore < SOGLIA_EVENTO)

        turno_precedente = turni_prima[-1] if turni_prima else None
        resa, resa_relativa = _controllo_a_posteriori(obs, memoria, turno_precedente)

        rapporto_per_la_norma = _rapporto_per_la_norma(rapporto, norma)
        turni[tick] = {"r": rapporto, "r_norma": rapporto_per_la_norma, "fattore": round(fattore, 3),
                       "maltempo": maltempo, "annunciato": eventi.maltempo,
                       "sole": somma_indice if giorni_validi else None,
                       "calo_a_posteriori": turni.get(tick, {}).get("calo_a_posteriori", False)}

        cali = _cali_recenti(turni, tick)
        allerta = eventi.maltempo or eventi.tipo_ignoto or cali >= CALI_PER_ALLERTA
        esito = {"fattore": round(fattore, 3), "maltempo": bool(maltempo),
                 "p_maltempo": p_evento if allerta else p_base,
                 "norma": round(norma * somma_forma / max(giorni_validi, 1), 3) if norma else None,
                 "indice_medio": round(somma_indice / giorni_validi, 3) if giorni_validi else None,
                 "evento": bool(eventi.maltempo),
                 "eventi": eventi.quanti, "cali_non_annunciati": cali,
                 "resa_kwp": round(resa, 4) if resa is not None else None,
                 "resa_relativa": round(resa_relativa, 3) if resa_relativa is not None else None}
    except Exception:  # noqa: BLE001  (il meteo non deve mai far perdere il turno)
        pass
    return esito


# ------------------------------------------------------------------ valori marginali a scenari

@dataclass
class _Scenario:
    """Uno scenario dei valori marginali: il suo peso e le serie orarie di tutta la comunità (kWh per ora)."""
    peso: float
    immissione: list[float]
    prelievo: list[float]


def _marginali_serie(immissione_oraria: list[float], prelievo_orario: list[float]
                     ) -> tuple[list[float], list[float]]:
    """Come analisi.analizza: frazione condivisa di un kWh in più immesso / prelevato, per fascia."""
    ore_per_fascia = ORE_GIORNO // FASCE
    peso_immissione, peso_prelievo = [0.0] * FASCE, [0.0] * FASCE
    immissione_condivisa, prelievo_condiviso = [0.0] * FASCE, [0.0] * FASCE
    for ora, (immissione, prelievo) in enumerate(zip(immissione_oraria, prelievo_orario)):
        fascia = (ora % ORE_GIORNO) // ore_per_fascia
        peso_immissione[fascia] += immissione + PESO_MINIMO_ORA_KWH
        peso_prelievo[fascia] += prelievo + PESO_MINIMO_ORA_KWH
        if immissione < prelievo:   # un kWh immesso in più qui sarebbe condiviso
            immissione_condivisa[fascia] += immissione + PESO_MINIMO_ORA_KWH
        if immissione > prelievo:   # un kWh prelevato in più qui sarebbe condiviso
            prelievo_condiviso[fascia] += prelievo + PESO_MINIMO_ORA_KWH
    marginale_immissione = [immissione_condivisa[fascia] / peso_immissione[fascia]
                            if peso_immissione[fascia] > 0 else 1.0 for fascia in range(FASCE)]
    marginale_prelievo = [prelievo_condiviso[fascia] / peso_prelievo[fascia]
                          if peso_prelievo[fascia] > 0 else 0.0 for fascia in range(FASCE)]
    return marginale_immissione, marginale_prelievo


def _serie_della_comunita(profili: dict, categoria_per_membro: dict, ore: int
                          ) -> tuple[list[float], list[float], list[float]]:
    """Somma ora per ora delle serie dei membri: (immissione, prelievo delle imprese, prelievo degli altri)."""
    immissione = [0.0] * ore
    prelievo_imprese, prelievo_altri = [0.0] * ore, [0.0] * ore
    for id_membro, profilo in profili.items():
        impresa = categoria_per_membro.get(id_membro) == "impresa"
        for ora, (immessa_kwh, prelevata_kwh) in enumerate(profilo.serie_oraria[:ore]):
            immissione[ora] += immessa_kwh
            if impresa:
                prelievo_imprese[ora] += prelevata_kwh
            else:
                prelievo_altri[ora] += prelevata_kwh
    return immissione, prelievo_imprese, prelievo_altri


def _scenari(immissione: list[float], prelievo_imprese: list[float], prelievo_altri: list[float],
             p_maltempo: float) -> list[_Scenario]:
    """I quattro scenari, nell'ordine: previsione (il peso che resta), maltempo, sereno, consumi delle
    imprese ridotti."""
    prelievo = [imprese + altri for imprese, altri in zip(prelievo_imprese, prelievo_altri)]
    p_maltempo = numero(p_maltempo, 0.0, P_MALTEMPO_MAX, P_MALTEMPO_DEFAULT)
    prelievo_imprese_ridotto = [imprese * SCENARIO_CONSUMI_IMPRESE + altri
                                for imprese, altri in zip(prelievo_imprese, prelievo_altri)]
    return [
        _Scenario(max(0.0, 1.0 - p_maltempo - P_SERENO - P_CONSUMI), immissione, prelievo),
        _Scenario(p_maltempo, [kwh * SCENARIO_MALTEMPO_IMM for kwh in immissione], prelievo),
        _Scenario(P_SERENO, [kwh * SCENARIO_SERENO_IMM for kwh in immissione], prelievo),
        _Scenario(P_CONSUMI, immissione, prelievo_imprese_ridotto),
    ]


def _media_degli_scenari(scenari: list[_Scenario]) -> tuple[list[float], list[float]]:
    """Marginali di immissione e di prelievo per fascia, mediati sugli scenari coi loro pesi."""
    somma_pesi = sum(scenario.peso for scenario in scenari) or 1.0
    marginale_immissione, marginale_prelievo = [0.0] * FASCE, [0.0] * FASCE
    for scenario in scenari:
        immissione_scenario, prelievo_scenario = _marginali_serie(scenario.immissione, scenario.prelievo)
        for fascia in range(FASCE):
            marginale_immissione[fascia] += scenario.peso / somma_pesi * immissione_scenario[fascia]
            marginale_prelievo[fascia] += scenario.peso / somma_pesi * prelievo_scenario[fascia]
    return marginale_immissione, marginale_prelievo


def marginali(analisi, membri: list[dict], p_maltempo: float) -> tuple[list[float], list[float]]:
    """Marginali di immissione e di prelievo per fascia, pesati sugli scenari (vedi _scenari). analisi è
    l'Analisi del turno, membri i membri attesi (id e categoria), p_maltempo il peso dello scenario di maltempo.
    Senza serie (primo turno), o se il conto fallisce, restano quelli dell'analisi."""
    try:
        categoria_per_membro = {membro["id"]: membro.get("categoria") for membro in membri
                                if isinstance(membro, dict)}
        ore = max((len(profilo.serie_oraria) for profilo in analisi.profili.values()), default=0)
        if ore == 0:
            return list(analisi.marginale_immissione), list(analisi.marginale_prelievo)
        immissione, prelievo_imprese, prelievo_altri = _serie_della_comunita(
            analisi.profili, categoria_per_membro, ore)
        return _media_degli_scenari(_scenari(immissione, prelievo_imprese, prelievo_altri, p_maltempo))
    except Exception:  # noqa: BLE001
        return list(analisi.marginale_immissione), list(analisi.marginale_prelievo)
