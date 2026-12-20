"""What-if: come sarebbe andata una partita registrata con un'altra strategia, contando anche ingressi e uscite.

Il ciclo chiuso di cer/cassa/libro_cassa.py tiene fissi membri, ingressi e uscite veri. Qui sopra si aggiunge un
modello di popolazione tarato su TUTTE le registrazioni (escludendo la partita che si rigioca, per non barare):

- uscite per offerta migliore: tasso per turno per gruppo di tipo e rapporto fra quanto il membro prende da noi e
  dal miglior rivale (listino + permanenza sui suoi kWh del turno); più un tasso fisso di altre uscite;
- offerte: accettazione per gruppo, libero o in un'altra CER, rapporto con la CER d'origine (o col miglior
  rivale) e fascia di bonus;
- ingressi spontanei (senza offerta): tasso per turno per gruppo, libero o no, rapporto col miglior rivale.
Le tabelle si stimano con un ritiro verso la cella più grossolana (stesso gruppo senza bonus, poi tutto).

Per ogni strategia: (1) ciclo chiuso → decisioni turno per turno e cassa a membri veri; (2) la popolazione
attesa evolve col modello sotto quelle decisioni (pesi frazionari: un candidato entra con la sua probabilità);
(3) energia condivisa = k_t × Σ_fasce min(immissione, prelievo) della popolazione, con k_t tarato sul periodo vero
(ore dentro la fascia), incentivo = tariffa vera del periodo × condivisa; (4) la cassa è quella del ciclo chiuso più
la differenza fra il modello con la popolazione attesa e il modello con la popolazione vera (stesse decisioni):
acconto 80% dell'incentivo, premi, permanenza, gestione, bonus in tre rate mensili, quote d'ingresso, sociale 12%.

La stessa catena applicata alle decisioni giocate dà "giocata (modello)": il confronto con i numeri veri dice
quanto sbaglia il modello. Limiti: i rivali giocano come nella registrazione (non reagiscono), le decisioni della
strategia si prendono sulle osservazioni vere (con i membri veri, non con quelli attesi), i kWh dei candidati
vengono dalle loro dichiarazioni scontate (mercato.energia_candidato).

Uso:
    .venv/bin/python strumenti/what_if.py                       # tutte le registrazioni, quattro strategie
    .venv/bin/python strumenti/what_if.py registrazioni/m261220-daae3b --json uscita.json
Nessuna rete, nessuna arena.
"""
from __future__ import annotations

import argparse
import json
import logging
import math
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

RADICE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RADICE))

from cer import config  # noqa: E402
from cer.cassa import libro_cassa  # noqa: E402
from cer.comuni import FASCE, data  # noqa: E402
from cer.mercato import (GIORNI_MESE, candidati_puliti, energia_candidato, listini_concorrenti, membri_attesi,  # noqa: E402
                         profili_tipo, solare_per_stimare_candidati, valore_listino)
from cer.osservazione.analisi import analizza, kwh_turno  # noqa: E402

REGISTRAZIONI = RADICE / "registrazioni"
GIOCATA = "giocata"
STRATEGIE = {
    "manche1": lambda: config.Config(STRATEGIA="manche1"),
    "finale": lambda: config.Config(STRATEGIA="finale"),
    "aggressiva": config.aggressiva,
}
GRUPPI = {"pmi_consumatrice": "pc", "pmi_prosumer": "pp", "piccola_industria": "pi",
          "produttore_immissione_totale": "pr"}
SOGLIE_RAPPORTO = (0.5, 0.8, 1.0, 1.2, 1.5, 2.5)
FORZA_RITIRO = 8.0             # peso (in osservazioni) della cella più grossolana
GIORNI_BLOCCO = 60             # permanenza minima dopo un ingresso (limits.permanenza_minima_giorni)
QUOTA_ACCONTO = 0.8
QUOTA_SOCIALE = 0.12
RATE_BONUS = 3
K_MIN, K_MAX = 0.2, 1.5        # taratura della condivisa per fascia sulle ore vere: fuori di qui è un dato rotto

log = logging.getLogger("what_if")


def _leggi(percorso: Path):
    try:
        return json.loads(percorso.read_text())
    except (OSError, ValueError):
        return None


def gruppo(tipo: str) -> str:
    return "fam" if str(tipo).startswith("famiglia") else GRUPPI.get(tipo, "altro")


def fascia_rapporto(rapporto: float | None) -> str:
    if rapporto is None:
        return "nd"
    for soglia in SOGLIE_RAPPORTO:
        if rapporto < soglia:
            return f"<{soglia}"
    return f">={SOGLIE_RAPPORTO[-1]}"


def fascia_bonus(bonus: float) -> str:
    return "0" if bonus <= 0 else "<=20" if bonus <= 20 else "<=100" if bonus <= 100 else "<=200" if bonus <= 200 else ">200"


# ------------------------------------------------------------------ lettura di una partita

@dataclass
class Turno:
    tick: int
    obs: dict
    dopo: dict | None              # osservazione del turno dopo (esiti del periodo)
    analisi: object
    analisi_dopo: object | None
    mesi: float
    rivali: dict                   # {id: (listino, permanenza)} in vigore nel periodo (dall'osservazione dopo)
    candidati: dict                # {id: candidato pulito} contattabili adesso (bloccati esclusi)
    solare: list
    forme: dict
    condivisa_vera: float | None   # kWh condivisi veri nel periodo
    tariffa_vera: float | None     # € per kWh condiviso nel periodo


@dataclass
class Partita:
    cartella: Path
    nostro_id: str
    tick_giorni: int
    turni: list[Turno]
    decisioni_giocate: dict
    iniziali: dict                 # {id: membro dell'osservazione 0}
    schede: dict                   # {id: ultimo record da candidato pulito visto}
    entrati_veri: dict             # {tick del periodo: [ (id, bonus) ]}
    usciti_veri: dict              # {tick del periodo: [ (id, motivo) ]}
    kwh_membri: dict = field(default_factory=dict)   # {(id, tick): (immissione, prelievo)} veri del periodo
    primo_ingresso: dict | None = None               # {id: tick del primo ingresso vero da noi}


def carica(cartella: Path) -> Partita | None:
    match_start = _leggi(cartella / "match_start.json") or {}
    osservazioni = []
    for tick in range(200):
        obs = _leggi(cartella / f"tick_{tick:03d}.json")
        if obs is None:
            break
        osservazioni.append(obs)
    if len(osservazioni) < 2:
        return None
    nostro_id = osservazioni[0]["cer"]["id"]
    schede: dict = {}
    turni, decisioni = [], {}
    kwh_membri: dict = {}
    entrati_veri, usciti_veri = defaultdict(list), defaultdict(list)
    analisi_prima = None
    for tick, obs in enumerate(osservazioni):
        dopo = osservazioni[tick + 1] if tick + 1 < len(osservazioni) else None
        analisi = analisi_prima or analizza(obs)
        analisi_dopo = analizza(dopo) if dopo is not None else None
        analisi_prima = analisi_dopo
        inizio = data(obs.get("tick_start"))
        candidati = {}
        for candidato in candidati_puliti(obs):
            schede[candidato["id"]] = candidato
            libero = data(candidato["libero_dal"])
            if not (libero and inizio and libero > inizio):
                candidati[candidato["id"]] = candidato
        membri = membri_attesi(analisi, obs)
        condivisa_vera = tariffa_vera = None
        rivali = {}
        if dopo is not None:
            rivali = {i: (l, p) for i, l, p in listini_concorrenti(dopo, nostro_id)}
            prima_ytd, dopo_ytd = obs["cer"].get("year_to_date") or {}, dopo["cer"].get("year_to_date") or {}
            delta_kwh = (dopo_ytd.get("energia_condivisa_kwh") or 0) - (prima_ytd.get("energia_condivisa_kwh") or 0)
            delta_eur = (dopo_ytd.get("incentivo_maturato") or 0) - (prima_ytd.get("incentivo_maturato") or 0)
            if delta_kwh > 0:  # a inizio anno il cumulato riparte: si salta
                condivisa_vera, tariffa_vera = delta_kwh, (delta_eur / delta_kwh if delta_eur > 0 else analisi.tariffa)
            for membro in analisi_dopo.membri:
                profilo = analisi_dopo.profili.get(membro["id"])
                if profilo is not None:
                    kwh_membri[(membro["id"], tick)] = kwh_turno(profilo, analisi_dopo.giorni, 1.0)
            ultimo = dopo["cer"].get("last_tick") or {}
            entrati_veri[tick] = [(e.get("id"), float(e.get("bonus_eur") or 0)) for e in ultimo.get("entrati") or []]
            usciti_veri[tick] = [(u.get("id"), u.get("motivo")) for u in ultimo.get("usciti") or []]
        decisione = _leggi(cartella / f"decisione_{tick:03d}.json")
        if decisione is not None:
            decisioni[tick] = decisione
        turni.append(Turno(tick, obs, dopo, analisi, analisi_dopo, analisi.giorni / GIORNI_MESE, rivali, candidati,
                           solare_per_stimare_candidati(obs, analisi), profili_tipo(analisi, membri),
                           condivisa_vera, tariffa_vera))
    iniziali = {m["id"]: m for m in osservazioni[0]["cer"]["members"]}
    return Partita(cartella, nostro_id, int(match_start.get("tick_days") or 15), turni, decisioni, iniziali, schede,
                   dict(entrati_veri), dict(usciti_veri), kwh_membri)


# ------------------------------------------------------------------ valori e rapporti

def _permanenza(decisione: dict) -> dict:
    perm = decisione.get("permanenza") or {}
    return {"non_impresa": float(perm.get("non_impresa_eur_mese") or 0), "impresa": float(perm.get("impresa_eur_mese") or 0)}


def _valore(listino, permanenza, categoria, immissione, prelievo, mesi) -> float:
    return valore_listino(listino, categoria, immissione, prelievo) + permanenza[categoria] * mesi


def rapporti(turno: Turno, decisione: dict, categoria: str, immissione, prelievo, origine: str | None):
    """(rapporto col miglior rivale, rapporto con la CER d'origine o None)."""
    nostro = _valore(decisione["listino"], _permanenza(decisione), categoria, immissione, prelievo, turno.mesi)
    valori = {i: _valore(l, p, categoria, immissione, prelievo, turno.mesi) for i, (l, p) in turno.rivali.items()}
    migliore = max(valori.values(), default=0.0)
    col_migliore = nostro / migliore if migliore > 1e-6 else None
    if origine is None:
        return col_migliore, None
    da_lei = valori.get(origine)
    return col_migliore, (nostro / da_lei if da_lei and da_lei > 1e-6 else None)


def _origine(candidato: dict, nostro_id: str) -> str | None:
    cer = candidato.get("cer_attuale")
    return cer if cer and cer != nostro_id else None


# ------------------------------------------------------------------ taratura delle tabelle

def conta(partita: Partita) -> dict:
    """Conteggi (successi, prove) per cella, dalla partita giocata: uscite, offerte, spontanei, altre uscite."""
    tabelle = {nome: defaultdict(lambda: [0, 0]) for nome in ("uscite", "offerte", "spontanei", "altre_uscite")}
    for turno in partita.turni:
        decisione = partita.decisioni_giocate.get(turno.tick)
        if turno.dopo is None or decisione is None or "listino" not in decisione:
            continue
        offerti = {o.get("candidate_id"): float(o.get("bonus_eur") or 0) for o in decisione.get("offerte") or []}
        esiti = {o.get("candidate_id"): o.get("esito") for o in turno.dopo["cer"]["last_tick"].get("offerte") or []}
        entrati = {i for i, _ in partita.entrati_veri.get(turno.tick, [])}
        for id_candidato, candidato in turno.candidati.items():
            immissione, prelievo = energia_candidato(candidato, turno.analisi, turno.solare, turno.forme)
            origine = _origine(candidato, partita.nostro_id)
            col_migliore, con_origine = rapporti(turno, decisione, candidato["categoria"], immissione, prelievo, origine)
            g, libero = gruppo(candidato["tipo"]), ("lib" if origine is None else "cer")
            if id_candidato in offerti:
                rapporto = con_origine if origine else col_migliore
                cella = tabelle["offerte"][(g, libero, fascia_rapporto(rapporto), fascia_bonus(offerti[id_candidato]))]
                cella[0] += esiti.get(id_candidato) == "accettata"
            else:
                cella = tabelle["spontanei"][(g, libero, fascia_rapporto(col_migliore))]
                cella[0] += id_candidato in entrati
            cella[1] += 1
        usciti = dict(partita.usciti_veri.get(turno.tick, []))
        for membro in membri_attesi(turno.analisi, turno.obs):
            if membro["bloccato"]:
                continue
            col_migliore, _ = rapporti(turno, decisione, membro["categoria"], membro["immissione"], membro["prelievo"], None)
            g = gruppo(membro["tipo"])
            cella = tabelle["uscite"][(g, fascia_rapporto(col_migliore))]
            cella[0] += usciti.get(membro["id"]) == "offerta_migliore"
            cella[1] += 1
            altra = tabelle["altre_uscite"][(g,)]
            altra[0] += membro["id"] in usciti and usciti[membro["id"]] != "offerta_migliore"
            altra[1] += 1
    return {nome: dict(celle) for nome, celle in tabelle.items()}


class Modello:
    """Probabilità per cella con ritiro verso la cella più grossolana (togliendo l'ultima chiave)."""

    def __init__(self, conteggi: list[dict]):
        self.celle: dict = {}
        for tabelle in conteggi:
            for nome, celle in tabelle.items():
                for chiave, (successi, prove) in celle.items():
                    for lunghezza in range(len(chiave) + 1):
                        cella = self.celle.setdefault((nome,) + tuple(chiave[:lunghezza]), [0, 0])
                        cella[0] += successi
                        cella[1] += prove

    def p(self, nome: str, *chiave) -> float:
        stima = None
        for lunghezza in range(len(chiave) + 1):
            successi, prove = self.celle.get((nome,) + tuple(chiave[:lunghezza]), (0, 0))
            if stima is None:
                stima = successi / prove if prove else 0.0
            else:
                stima = (successi + FORZA_RITIRO * stima) / (prove + FORZA_RITIRO)
        return min(max(stima or 0.0, 0.0), 1.0)


# ------------------------------------------------------------------ popolazione attesa

@dataclass
class Membro:
    peso: float
    tipo: str
    categoria: str
    dal_tick: int | None           # None: membro iniziale (si guarda `since`)
    since: object = None
    scheda: dict | None = None     # per chi entra dal modello: i kWh si stimano dalle dichiarazioni


def _kwh_membro(partita: Partita, turno: Turno, id_membro: str, membro: Membro, ultimi: dict):
    """kWh del periodo: veri se il membro c'era davvero, altrimenti l'ultimo valore noto, altrimenti dichiarati."""
    veri = partita.kwh_membri.get((id_membro, turno.tick))
    if veri is not None:
        ultimi[id_membro] = veri
        return veri
    scheda = membro.scheda or partita.schede.get(id_membro)
    if scheda is not None:
        return energia_candidato(scheda, turno.analisi, turno.solare, turno.forme)
    return ultimi.get(id_membro, ([0.0] * FASCE, [0.0] * FASCE))


def _bloccato(partita: Partita, turno: Turno, membro: Membro) -> bool:
    fine = data(turno.obs.get("tick_end"))
    if membro.dal_tick is not None:
        return (turno.tick - membro.dal_tick) * partita.tick_giorni < GIORNI_BLOCCO
    dal = data(membro.since)
    return bool(dal and fine and dal + timedelta(days=GIORNI_BLOCCO) > fine)


@dataclass
class Periodo:
    tick: int
    membri: float
    ingressi: float
    uscite: float
    condivisa: float
    incentivo: float
    premi: float
    permanenza: float
    gestione: float
    bonus_impegnati: float
    quote: float
    per_gruppo: dict = field(default_factory=dict)   # membri attesi per gruppo di tipo
    immissione: float = 0.0
    prelievo: float = 0.0


def evolvi(partita: Partita, decisioni: dict, modello: Modello | None) -> list[Periodo]:
    """Periodi della partita sotto `decisioni`. Con `modello` None la popolazione è quella vera (ingressi e uscite
    registrati); altrimenti quella attesa dal modello."""
    popolazione = {i: Membro(1.0, m.get("type", ""), "impresa" if m.get("category") == "impresa" else "non_impresa",
                             None, m.get("since")) for i, m in partita.iniziali.items()}
    da_prendere = defaultdict(lambda: 1.0)          # massa di ogni candidato non ancora entrata
    for i in popolazione:
        da_prendere[i] = 0.0
    ultimi: dict = {}
    periodi = []
    cfg = config.Config()
    for turno in partita.turni:
        decisione = decisioni.get(turno.tick) or partita.decisioni_giocate.get(turno.tick)
        if turno.dopo is None or decisione is None or "listino" not in decisione:
            continue
        permanenza = _permanenza(decisione)
        offerti = {o.get("candidate_id"): float(o.get("bonus_eur") or 0) for o in decisione.get("offerte") or []}
        ingressi = uscite = bonus = 0.0
        nuovi: dict = {}
        if modello is None:
            for id_membro, bonus_vero in partita.entrati_veri.get(turno.tick, []):
                scheda = partita.schede.get(id_membro) or {}
                nuovi[id_membro] = Membro(1.0, scheda.get("tipo", ""), scheda.get("categoria", "non_impresa"),
                                          turno.tick, scheda=None)
                bonus += offerti.get(id_membro, bonus_vero)
                ingressi += 1
            for id_membro, _ in partita.usciti_veri.get(turno.tick, []):
                if id_membro in popolazione:
                    uscite += popolazione.pop(id_membro).peso
        else:
            # uscite dei membri attesi
            for id_membro, membro in list(popolazione.items()):
                if _bloccato(partita, turno, membro):
                    continue
                immissione, prelievo = _kwh_membro(partita, turno, id_membro, membro, ultimi)
                col_migliore, _ = rapporti(turno, decisione, membro.categoria, immissione, prelievo, None)
                g = gruppo(membro.tipo)
                p = modello.p("uscite", g, fascia_rapporto(col_migliore)) + modello.p("altre_uscite", g)
                via = membro.peso * min(p, 1.0)
                membro.peso -= via
                uscite += via
            # ingressi: candidati di adesso più chi nella partita vera era già entrato da noi
            contattabili = dict(turno.candidati)
            inizio = data(turno.obs.get("tick_start"))
            for id_scheda, scheda in partita.schede.items():
                if id_scheda in contattabili or da_prendere[id_scheda] <= 0:
                    continue
                if _era_nostro(partita, id_scheda, turno.tick):
                    libero = data(scheda["libero_dal"])
                    if not (libero and inizio and libero > inizio):
                        contattabili[id_scheda] = scheda
            for id_candidato, candidato in contattabili.items():
                massa = da_prendere[id_candidato]
                if massa <= 1e-9:
                    continue
                immissione, prelievo = energia_candidato(candidato, turno.analisi, turno.solare, turno.forme)
                origine = _origine(candidato, partita.nostro_id)
                col_migliore, con_origine = rapporti(turno, decisione, candidato["categoria"], immissione, prelievo,
                                                     origine)
                g, libero = gruppo(candidato["tipo"]), ("lib" if origine is None else "cer")
                if id_candidato in offerti:
                    rapporto = con_origine if origine else col_migliore
                    p = modello.p("offerte", g, libero, fascia_rapporto(rapporto), fascia_bonus(offerti[id_candidato]))
                    bonus += massa * p * offerti[id_candidato]
                else:
                    p = modello.p("spontanei", g, libero, fascia_rapporto(col_migliore))
                entra = massa * p
                if entra <= 1e-9:
                    continue
                da_prendere[id_candidato] = massa - entra
                ingressi += entra
                nuovi[id_candidato] = Membro(entra, candidato["tipo"], candidato["categoria"], turno.tick,
                                             scheda=candidato)
        for id_nuovo, nuovo in nuovi.items():
            if id_nuovo in popolazione and modello is not None:
                popolazione[f"{id_nuovo}@{turno.tick}"] = nuovo
            else:
                popolazione[id_nuovo] = nuovo
        # energia e soldi del periodo
        immissione_tot, prelievo_tot = [0.0] * FASCE, [0.0] * FASCE
        premi = perm = 0.0
        membri = 0.0
        for chiave, membro in popolazione.items():
            id_membro = chiave.split("@")[0]
            if membro.peso <= 1e-9:
                continue
            immissione, prelievo = _kwh_membro(partita, turno, id_membro, membro, ultimi)
            membri += membro.peso
            for f in range(FASCE):
                immissione_tot[f] += membro.peso * immissione[f]
                prelievo_tot[f] += membro.peso * prelievo[f]
            premi += membro.peso * valore_listino(decisione["listino"], membro.categoria, immissione, prelievo)
            perm += membro.peso * permanenza[membro.categoria] * turno.mesi
        per_fascia = sum(min(immissione_tot[f], prelievo_tot[f]) for f in range(FASCE))
        per_gruppo = defaultdict(float)
        for membro in popolazione.values():
            per_gruppo[gruppo(membro.tipo)] += membro.peso
        periodi.append(Periodo(turno.tick, membri, ingressi, uscite, per_fascia, 0.0, premi, perm,
                               (cfg.GESTIONE_FISSA_MESE + cfg.GESTIONE_MEMBRO_MESE * membri) * turno.mesi, bonus,
                               cfg.QUOTA_INGRESSO_EUR * ingressi, {g: round(n, 1) for g, n in per_gruppo.items()},
                               sum(immissione_tot), sum(prelievo_tot)))
    return periodi


def _era_nostro(partita: Partita, id_membro: str, tick: int) -> bool:
    """True se nella partita vera il candidato era già entrato da noi prima del turno (e quindi non compare più
    fra i candidati): nel what-if può ancora essere preso."""
    if partita.primo_ingresso is None:
        partita.primo_ingresso = {}
        for t in sorted(partita.entrati_veri):
            for i, _ in partita.entrati_veri[t]:
                partita.primo_ingresso.setdefault(i, t)
    primo = partita.primo_ingresso.get(id_membro)
    return primo is not None and primo < tick


def tara_condivisa(partita: Partita, reale: list[Periodo]) -> dict:
    """{tick: (k, tariffa)}: k = condivisa vera / Σ_fasce min(immissione, prelievo) della popolazione vera."""
    taratura = {}
    per_tick = {turno.tick: turno for turno in partita.turni}
    for periodo in reale:
        turno = per_tick[periodo.tick]
        if turno.condivisa_vera and periodo.condivisa > 0:
            taratura[periodo.tick] = (min(max(turno.condivisa_vera / periodo.condivisa, K_MIN), K_MAX), turno.tariffa_vera)
    # periodi senza dato (inizio anno): k e tariffa medi
    if taratura:
        k_medio = sum(k for k, _ in taratura.values()) / len(taratura)
        tariffa_media = sum(t for _, t in taratura.values()) / len(taratura)
        for turno in partita.turni:
            taratura.setdefault(turno.tick, (k_medio, tariffa_media))
    return taratura


def applica_taratura(periodi: list[Periodo], taratura: dict) -> None:
    for periodo in periodi:
        k, tariffa = taratura.get(periodo.tick, (1.0, 0.0))
        periodo.condivisa *= k
        periodo.incentivo = periodo.condivisa * tariffa


def _flussi(periodi: list[Periodo], giorni_turno: int) -> dict:
    """{tick: euro} di cassa del modello al turno dopo il periodo (bonus in tre rate mensili)."""
    turni_per_rata = max(1, round(30 / max(giorni_turno, 1)))
    flussi = defaultdict(float)
    for periodo in periodi:
        netto = (QUOTA_ACCONTO - QUOTA_SOCIALE) * periodo.incentivo - periodo.premi - periodo.permanenza \
            - periodo.gestione + periodo.quote
        flussi[periodo.tick + 1] += netto
        for rata in range(RATE_BONUS):
            flussi[periodo.tick + 1 + rata * turni_per_rata] += periodo.bonus_impegnati / RATE_BONUS
    return flussi


# ------------------------------------------------------------------ una strategia su una partita

def rigioca(partita: Partita, cfg: config.Config | None, modello: Modello) -> dict:
    """Esito di una strategia (cfg None = decisioni giocate) sulla partita."""
    if cfg is None:
        decisioni = dict(partita.decisioni_giocate)
        cassa_ciclo = [t.obs["cer"]["cash_cents"] / 100 for t in partita.turni]
        ticks_ciclo = [t.tick for t in partita.turni]
    else:
        ciclo = libro_cassa.ciclo_chiuso(str(partita.cartella), cfg)
        decisioni = ciclo["decisioni"]
        cassa_ciclo = ciclo["simulazione"]["cassa_eur"]
        ticks_ciclo = ciclo["simulazione"]["ticks"]
    reale = evolvi(partita, decisioni, None)
    atteso = evolvi(partita, decisioni, modello)
    taratura = tara_condivisa(partita, evolvi(partita, partita.decisioni_giocate, None))
    applica_taratura(reale, taratura)
    applica_taratura(atteso, taratura)
    flussi_reale, flussi_atteso = _flussi(reale, partita.tick_giorni), _flussi(atteso, partita.tick_giorni)
    cassa, differenza = [], 0.0
    for tick, cassa_tick in zip(ticks_ciclo, cassa_ciclo):
        differenza += flussi_atteso.get(tick, 0.0) - flussi_reale.get(tick, 0.0)
        cassa.append(cassa_tick + differenza)
    incentivo = sum(p.incentivo for p in atteso)
    return {
        "membri_fine": round(atteso[-1].membri, 1) if atteso else None,
        "membri_medi": round(sum(p.membri for p in atteso) / max(len(atteso), 1), 1),
        "ingressi": round(sum(p.ingressi for p in atteso), 1),
        "uscite": round(sum(p.uscite for p in atteso), 1),
        "incentivo_eur": round(incentivo),
        "sociale_12_eur": round(QUOTA_SOCIALE * incentivo),
        "premi_eur": round(sum(p.premi for p in atteso)),
        "bonus_eur": round(sum(p.bonus_impegnati for p in atteso)),
        "cassa_minima_eur": round(min(cassa)) if cassa else None,
        "cassa_fine_eur": round(cassa[-1]) if cassa else None,
        "conguaglio_eur": round((1 - QUOTA_ACCONTO) * incentivo),
        "offerte": sum(len(d.get("offerte") or []) for d in decisioni.values()),
        "gruppi_fine": atteso[-1].per_gruppo if atteso else {},
        "per_turno": [{"tick": p.tick, "membri": round(p.membri, 1), "gruppi": p.per_gruppo,
                       "immissione": round(p.immissione), "prelievo": round(p.prelievo), "ingressi": round(p.ingressi, 2),
                       "uscite": round(p.uscite, 2), "incentivo": round(p.incentivo), "premi": round(p.premi),
                       "bonus": round(p.bonus_impegnati)} for p in atteso],
        "cassa_per_turno": [round(c) for c in cassa],
    }


def numeri_veri(partita: Partita) -> dict:
    ultima = partita.turni[-1].obs
    ytd = ultima["cer"].get("year_to_date") or {}
    cassa = [t.obs["cer"]["cash_cents"] / 100 for t in partita.turni]
    return {"membri_fine": len(ultima["cer"]["members"]),
            "membri_medi": round(sum(len(t.obs["cer"]["members"]) for t in partita.turni) / len(partita.turni), 1),
            "ingressi": sum(len(v) for v in partita.entrati_veri.values()),
            "uscite": sum(len(v) for v in partita.usciti_veri.values()),
            "incentivo_eur": round(ytd.get("incentivo_maturato") or 0),
            "cassa_minima_eur": round(min(cassa)), "cassa_fine_eur": round(cassa[-1])}


def tutte_le_registrazioni() -> list[Path]:
    return sorted(p for p in REGISTRAZIONI.iterdir() if (p / "tick_001.json").exists())


def confronta(cartelle: list[Path], strategie: list[str]) -> dict:
    """Le tabelle si stimano su tutte le registrazioni, ognuna si rigioca con un modello che non la conosce."""
    partite = {c.name: carica(c) for c in tutte_le_registrazioni()}
    partite = {nome: p for nome, p in partite.items() if p is not None and len(p.turni) > 2}
    conteggi = {nome: conta(p) for nome, p in partite.items()}
    scelte = {Path(c).resolve().name for c in cartelle}
    esito = {}
    for nome, partita in partite.items():
        if nome not in scelte:
            continue
        # il modello non vede la partita che rigioca
        modello = Modello([c for altro, c in conteggi.items() if altro != nome])
        righe = {"vera": numeri_veri(partita), "giocata (modello)": rigioca(partita, None, modello)}
        for strategia in strategie:
            try:
                righe[strategia] = rigioca(partita, STRATEGIE[strategia](), modello)
            except Exception as errore:  # noqa: BLE001
                log.exception("what-if: %s su %s fallita", strategia, nome)
                righe[strategia] = {"errore": str(errore)}
        esito[nome] = righe
    return esito


COLONNE = ("membri_fine", "membri_medi", "ingressi", "uscite", "incentivo_eur", "premi_eur", "bonus_eur",
           "cassa_minima_eur", "cassa_fine_eur", "conguaglio_eur", "offerte")


def stampa(esito: dict) -> None:
    for nome, righe in esito.items():
        print(f"\n== {nome}")
        print(f"{'':20}" + "".join(f"{c[:12]:>13}" for c in COLONNE))
        for etichetta, riga in righe.items():
            if "errore" in riga:
                print(f"{etichetta:20} errore: {riga['errore']}")
                continue
            print(f"{etichetta:20}" + "".join(f"{(riga.get(c) if riga.get(c) is not None else ''):>13}" for c in COLONNE))


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("cartelle", nargs="*", type=Path)
    parser.add_argument("--strategie", default=",".join(STRATEGIE))
    parser.add_argument("--json", type=Path)
    argomenti = parser.parse_args()
    logging.basicConfig(level=logging.ERROR)
    cartelle = argomenti.cartelle or tutte_le_registrazioni()
    esito = confronta(cartelle, [s for s in argomenti.strategie.split(",") if s])
    stampa(esito)
    if argomenti.json:
        argomenti.json.write_text(json.dumps(esito, indent=1))


if __name__ == "__main__":
    main()
