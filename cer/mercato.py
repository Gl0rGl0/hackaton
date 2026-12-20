"""Il mercato visto dalla nostra CER: membri attesi nel turno (kWh per fascia, vincolo di permanenza),
candidati con valori resi plausibili, listini dei concorrenti, costo e valore di un listino, e le costanti
fisiche con cui si stima l'energia di chi non è ancora membro. Nessun testo libero viene letto qui.

Un *listino* è un dizionario {categoria: {"immissione": [€/kWh per fascia], "prelievo": [€/kWh per fascia]}} con
le categorie "non_impresa" e "impresa". Un *membro atteso* è un dizionario con `id`, `tipo`, `categoria`,
`immissione` e `prelievo` (kWh attesi nel turno per fascia) e `bloccato` (non può ancora uscire).
"""
from __future__ import annotations

from datetime import date, timedelta

from cer import config
from cer.comuni import CATEGORIE, FASCE, candidati, come_dict, come_lista, data, limite, numero
from cer.osservazione.analisi import (CONSUMO_MAX_TIPO, INDICE_SOLARE_MAX, KWP_MAX_TIPO, ORE_FASCIA, PRODUTTORI,
                                      Analisi, kwh_turno, valore)

CANALI = ("immissione", "prelievo")

# ---- costanti tarate sulla prova del 19/12 ----
GESTIONE_PER_MEMBRO = 0.83      # €/turno
PERMANENZA_MIN_GIORNI = 55      # misurata: chi entra resta almeno ~55 giorni
ORIZZONTE_MAX = 6               # turni di margine contati per un nuovo membro
PR_FOTOVOLTAICO = 0.8           # kWh per kWp per unità di indice solare
FRAZIONE_IMMESSA = {"famiglia_prosumer": 0.6, "pmi_prosumer": 0.45,
                    "piccola_industria": 0.7, "produttore_immissione_totale": 1.0}
FRAZIONE_IMMESSA_TIPO_IGNOTO = 0.6
PROFILO_CONSUMO = [0.12, 0.13, 0.19, 0.19, 0.18, 0.19]  # di riserva, se non abbiamo membri dello stesso tipo
SCONTO_DICHIARAZIONI = 0.8      # i candidati gonfiano kWp e consumi
QUOTA_PRELIEVO_PRODUTTORE = 0.6  # chi ha un impianto preleva dalla rete solo una parte del suo consumo
GIORNI_ANNO = 365
GIORNI_MESE = 30.4              # giorni medi di un mese, per passare dai giorni del turno ai mesi

# ---- limiti di plausibilità dei dati letti ----
KWP_MAX_TIPO_IGNOTO = 1000.0
CONSUMO_MAX_TIPO_IGNOTO = 3e6
BATTERIA_MAX_KWH = 2000
ID_CER_LUNGHEZZA_MAX = 40
LISTINO_MAX_DEFAULT = 0.3       # €/kWh, se il limite manca nell'osservazione
PERMANENZA_CONCORRENTE_MAX = 50  # €/mese
PRELIEVO_MINIMO_PER_FORMA_KWH = 1  # sotto questo prelievo nel turno un membro non dice nulla sulla forma del tipo


# ------------------------------------------------------------------ candidati

def candidati_puliti(obs: dict) -> list[dict]:
    """Candidati con valori resi plausibili (usato anche dal riassunto per Gemini). Nessun testo libero.
    Ogni candidato: id, tipo, categoria, kwp, consumo_kwh (annuo), batteria_kwh, cer_attuale, libero_dal."""
    tipi_ammessi = {tipo for tipo in come_lista(limite(obs, "tipi_candidato", [])) if isinstance(tipo, str)}
    puliti = []
    for candidato in candidati(obs):
        id_candidato, tipo = candidato.get("id"), candidato.get("type")
        if not isinstance(id_candidato, str) or not isinstance(tipo, str):
            continue
        if tipi_ammessi and tipo not in tipi_ammessi:
            continue
        kwp = numero(candidato.get("kwp"))
        consumo_kwh = numero(candidato.get("consumo_annuo_stimato_kwh"))
        cer_attuale = candidato.get("cer_attuale")
        id_cer_leggibile = isinstance(cer_attuale, str) and len(cer_attuale) <= ID_CER_LUNGHEZZA_MAX
        puliti.append({
            "id": id_candidato,
            "tipo": tipo,
            "categoria": "impresa" if candidato.get("category") == "impresa" else "non_impresa",
            # valori assurdi = dato sbagliato, non "candidato enorme"
            "kwp": kwp if kwp <= KWP_MAX_TIPO.get(tipo, KWP_MAX_TIPO_IGNOTO) else 0.0,
            "consumo_kwh": consumo_kwh if consumo_kwh <= CONSUMO_MAX_TIPO.get(tipo, CONSUMO_MAX_TIPO_IGNOTO) else 0.0,
            "batteria_kwh": numero(candidato.get("battery_kwh"), 0, BATTERIA_MAX_KWH),
            "cer_attuale": cer_attuale if id_cer_leggibile else None,
            "libero_dal": str(candidato.get("libero_dal") or "")[:10],
        })
    return puliti


def e_produttore(candidato: dict) -> bool:
    """Il candidato (già pulito) ha un impianto che immette in rete."""
    return candidato["tipo"] in PRODUTTORI and candidato["kwp"] > 0


def cer_di_origine(candidato: dict, nostro_id) -> str | None:
    """Id della CER (diversa dalla nostra) in cui il candidato (già pulito) sta adesso, None se è libero."""
    cer_attuale = candidato["cer_attuale"]
    return cer_attuale if cer_attuale and cer_attuale != nostro_id else None


def energia_candidato(candidato: dict, analisi: Analisi, solare: list[float],
                      forme_consumo: dict[str, list[float]]) -> tuple[list[float], list[float]]:
    """(immissione, prelievo) in kWh per fascia che il candidato (già pulito) porterebbe nel prossimo turno.
    L'immissione viene dai kWp dichiarati (scontati) e dal sole previsto per fascia; il prelievo dal consumo
    annuo dichiarato (scontato), riportato ai giorni del turno e distribuito con la forma dei nostri membri dello
    stesso tipo (`forme_consumo`, da profili_tipo)."""
    tipo = candidato["tipo"]
    produttore = e_produttore(candidato)
    immissione = [0.0] * FASCE
    if produttore:
        kwp = candidato["kwp"] * SCONTO_DICHIARAZIONI
        frazione_immessa = FRAZIONE_IMMESSA.get(tipo, FRAZIONE_IMMESSA_TIPO_IGNOTO)
        immissione = [kwp * solare[fascia] * PR_FOTOVOLTAICO * frazione_immessa for fascia in range(FASCE)]
    consumo_turno = candidato["consumo_kwh"] * SCONTO_DICHIARAZIONI * analisi.giorni / GIORNI_ANNO
    forma = forme_consumo.get(tipo, PROFILO_CONSUMO)
    quota_prelevata = QUOTA_PRELIEVO_PRODUTTORE if produttore else 1.0
    prelievo = [consumo_turno * forma[fascia] * quota_prelevata for fascia in range(FASCE)]
    return immissione, prelievo


# ------------------------------------------------------------------ listini

def listini_concorrenti(obs: dict, nostro_id) -> list[tuple[str, dict, dict]]:
    """Per ogni altra CER: (id, listino, permanenza), con il listino riportato dentro i limiti e la permanenza
    come {categoria: €/mese}."""
    listino_max = numero(limite(obs, "listino_max_eur_kwh", LISTINO_MAX_DEFAULT))
    concorrenti = []
    for cer in come_lista(come_dict(obs.get("market")).get("cers")):
        cer = come_dict(cer)
        if not isinstance(cer.get("id"), str) or cer.get("id") == nostro_id:
            continue
        listino = {}
        for categoria in CATEGORIE:
            listino_categoria = come_dict(come_dict(cer.get("listino")).get(categoria))
            listino[categoria] = {}
            for canale in CANALI:
                prezzi_grezzi = (come_lista(listino_categoria.get(canale)) + [0] * FASCE)[:FASCE]
                listino[categoria][canale] = [numero(prezzo, 0, listino_max) for prezzo in prezzi_grezzi]
        permanenza_grezza = come_dict(cer.get("permanenza"))
        permanenza = {categoria: numero(permanenza_grezza.get(f"{categoria}_eur_mese"), 0, PERMANENZA_CONCORRENTE_MAX)
                      for categoria in CATEGORIE}
        concorrenti.append((cer["id"], listino, permanenza))
    return concorrenti


def valore_listino(listino: dict, categoria: str, immissione: list[float], prelievo: list[float]) -> float:
    """€ che il listino paga nel turno a chi, in quella categoria, immette e preleva i kWh dati (per fascia)."""
    return sum(listino[categoria]["immissione"][fascia] * immissione[fascia]
               + listino[categoria]["prelievo"][fascia] * prelievo[fascia] for fascia in range(FASCE))


def costo_listino(listino, membri, categoria=None) -> float:
    """€ di premi che il listino costa nel turno sui membri attesi (solo quelli della categoria, se data)."""
    return sum(listino[membro["categoria"]]["immissione"][fascia] * membro["immissione"][fascia]
               + listino[membro["categoria"]]["prelievo"][fascia] * membro["prelievo"][fascia]
               for membro in membri if categoria is None or membro["categoria"] == categoria
               for fascia in range(FASCE))


# ------------------------------------------------------------------ membri

def membri_attesi(analisi: Analisi, obs: dict, ctx: dict | None = None) -> list[dict]:
    """I membri con un profilo pulito, con i kWh attesi nel prossimo turno per fascia. `bloccato` dice che il
    vincolo di permanenza scade dopo la fine del turno: il membro non può ancora uscire."""
    fine_turno = data(obs.get("tick_end")) or date.max
    cfg = config.da_contesto(ctx)
    giorni_vincolo = cfg.VINCOLO_GIORNI if (cfg.USA_APERTURA or cfg.finale) else PERMANENZA_MIN_GIORNI
    attesi = []
    for membro in analisi.membri:
        profilo = analisi.profili.get(membro["id"])
        if profilo is None:
            continue
        immissione, prelievo = kwh_turno(profilo, analisi.giorni, analisi.rapporto_solare)
        membro_dal = data(membro.get("since"))
        attesi.append({
            "id": membro["id"], "tipo": str(membro.get("type")),
            "categoria": "impresa" if membro.get("category") == "impresa" else "non_impresa",
            "immissione": immissione, "prelievo": prelievo,
            "bloccato": bool(membro_dal and membro_dal + timedelta(days=giorni_vincolo) > fine_turno),
        })
    return attesi


def profili_tipo(analisi: Analisi, membri) -> dict[str, list[float]]:
    """{tipo: forma del prelievo}: per ogni tipo di membro, la quota del prelievo che cade in ogni fascia (somma
    1), media dei membri attesi di quel tipo. Serve a distribuire sulle fasce il consumo dichiarato dai candidati."""
    somma_forme: dict[str, list[float]] = {}
    for membro in membri:
        prelievo_totale = sum(membro["prelievo"])
        if prelievo_totale > PRELIEVO_MINIMO_PER_FORMA_KWH:
            somma_tipo = somma_forme.setdefault(membro["tipo"], [0.0] * FASCE)
            for fascia in range(FASCE):
                somma_tipo[fascia] += membro["prelievo"][fascia] / prelievo_totale
    return {tipo: [quota / sum(somma_tipo) for quota in somma_tipo]
            for tipo, somma_tipo in somma_forme.items() if sum(somma_tipo) > 0}


# ------------------------------------------------------------------ sole

def solare_fasce(obs: dict) -> list[float]:
    """Somma dell'indice solare previsto nel turno, per fascia."""
    per_fascia = [0.0] * FASCE
    for giorno in come_lista(come_dict(obs.get("forecast")).get("indice_solare")):
        for ora, indice_grezzo in enumerate(come_lista(giorno)[:24]):
            indice = valore(indice_grezzo)
            if indice is not None and indice <= INDICE_SOLARE_MAX:
                per_fascia[ora // ORE_FASCIA] += indice
    return per_fascia


def solare_per_stimare_candidati(obs: dict, analisi: Analisi) -> list[float]:
    """Sole del prossimo turno per fascia, con cui stimare l'immissione dei candidati: la previsione
    dell'osservazione oppure, se manca, la resa per kWp dei nostri impianti riportata ai giorni del turno."""
    solare = solare_fasce(obs)
    if sum(solare) <= 0:
        solare = [resa * analisi.giorni for resa in analisi.kwh_per_kwp_giorno]
    return solare
