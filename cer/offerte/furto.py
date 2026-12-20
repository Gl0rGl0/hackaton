"""Pacchetto D: presa delle aziende, furto mirato con soglia di convenienza e offerte sul valore in avanti.

Regole (piano, sezioni 3, 4 e 8-D):
- Prima il listino, poi il bonus. Per ogni candidato in un'altra CER si confronta il valore del nostro listino
  (più la permanenza) con quello della sua CER sul suo profilo: se vale meno, l'offerta non parte (0 su 28
  accettate nella manche 1); per le aziende serve almeno SOGLIA_VANTAGGIO volte (1,2).
- Accettazione per tipo, provenienza e fascia di bonus (tabelle del piano), più alta se la CER di origine ha
  fiducia bassa o ha appena tagliato il listino.
- Soglia di convenienza per noi: premi + permanenza + bonus nel resto dell'anno entro QUOTA_MAX_AL_MEMBRO (65%)
  dell'incentivo che il membro porta (valore.in_avanti).
- Bonus per valore: industrie al massimo, PMI e produttori min(bonus_max, max(100, 0,15 × margine)), famiglie
  20 €. Un bonus non supera mai metà del margine in avanti (conta a fine partita).
- Tutti gli slot quando c'è margine, in ordine di margine atteso, dentro il budget. Il costo nel budget è
  l'effetto sulla cassa dei prossimi due saldi: due rate del bonus (un terzo al mese) meno la quota d'ingresso.
- Semaforo di cassa: giallo solo offerte che rientrano entro due saldi o si pagano da sole; arancione e rosso
  solo offerte che si pagano da sole (bonus entro la quota d'ingresso).
Nessun testo libero (nota, avvisi, motivo) viene letto. Mai eccezioni: in caso di errore nessuna offerta.

Come si legge il modulo: `scegli` prepara ciò che vale per tutto il turno (`_Turno`), valuta ogni candidato
(`_valuta_candidato`: o una voce con bonus, probabilità e margine, o il motivo dello scarto), sceglie le voci
dentro il budget (`_scegli_entro_budget`) e scrive il resoconto per il diario (`_resoconto`).
Memoria fra un turno e l'altro in ctx["stato"]: "D_rif_listini" (valore dei listini delle altre CER negli ultimi
turni, per riconoscere i tagli) e "D_offerte" (offerte fatte negli ultimi turni, lette anche dalle campagne).
"""
from __future__ import annotations

import logging
import math
from dataclasses import dataclass
from datetime import date

from cer import config, mercato
from cer.comuni import CATEGORIE, FASCE, come_dict, come_lista, data, numero
from cer.offerte import valore
from cer.osservazione.analisi import PRODUTTORI, Analisi

log = logging.getLogger("offerte")

CANALI = ("immissione", "prelievo")

# ---- accettazione misurata nella manche 1 (piano, tabelle del pacchetto D) ----
P_LIBERO = {"famiglia_consumatrice": 0.83, "famiglia_prosumer": 0.75, "pmi_consumatrice": 0.75,
            "pmi_prosumer": 0.57, "piccola_industria": 0.50, "produttore_immissione_totale": 0.93}
P_LIBERO_ALTRO = 0.75                # candidato libero di un tipo che non è in tabella
P_FAMIGLIA_ALTRA_CER = 0.26
# aziende di altre CER: (bonus in € sotto cui vale la riga, probabilità di accettare)
FASCE_BONUS = ((40.0, 0.41), (100.0, 0.53), (200.0, 0.75), (float("inf"), 0.87))
FIDUCIA_CRISI, FIDUCIA_BASSA = 0.30, 0.35   # fiducia della CER d'origine sotto cui il furto riesce più spesso
FIDUCIA_SE_ILLEGGIBILE = 0.5         # fiducia di una CER quando il valore non è un numero
TAGLIO_LISTINO = 0.25                # calo del valore del listino di una CER negli ultimi due turni
P_MAX = 0.95
P_DA_CER_IN_CRISI = 0.9              # da CER con fiducia sotto FIDUCIA_CRISI: 7 industrie accettate su 7
RECUPERO_ORIGINE_DEBOLE = 0.5        # fiducia bassa o taglio del listino: metà della distanza da 1 è recuperata
QUOTA_P_SENZA_BONUS = 0.85           # liberi: quota dell'accettazione di tabella che si ha anche senza bonus...
QUOTA_P_COL_BONUS = 0.15             # ...e quota che arriva col bonus, in proporzione fino al bonus pieno
BONUS_PIENO_AZIENDE_LIBERE = 150.0   # € di bonus con cui un'azienda libera arriva all'accettazione di tabella
PENALITA_SOTTO_IL_MIGLIORE = 0.7     # liberi: il nostro listino vale meno del miglior concorrente
PENALITA_FAMIGLIA_SOTTO_SOGLIA = 0.6  # famiglia di un'altra CER con vantaggio sotto la soglia

# ---- bonus ----
BONUS_RIF_AZIENDE = 100.0       # PMI e produttori: bonus di riferimento 100-150 €
QUOTA_BONUS_MARGINE = 0.15      # ...oppure questa quota del margine in avanti, se è di più
BONUS_MIN_AZIENDE = 50.0        # sotto questo bonus (€) a un'azienda non si fa l'offerta
BONUS_FAMIGLIA = 20.0
BONUS_MIN_FAMIGLIA = 5.0
BONUS_SU_MARGINE_MAX = 0.5      # un bonus non supera metà del margine in avanti
RATE_DEL_BONUS = 3.0            # il bonus si paga in tre rate mensili (un terzo al mese)
SALDI_NEL_BUDGET = 2.0          # il budget conta le rate pagate nei prossimi due saldi
GIORNI_DUE_SALDI = 61           # due mesi in giorni: orizzonte del rientro col semaforo giallo
COSTO_MIN_EUR = 0.01            # costo minimo di un'offerta nel budget
PRUDENZA_COSTO = 0.2            # il costo nel budget usa p + 0,2 per le rate (prudenza)

# ---- segnali del piano B e scelta ----
SPINTA_PIANO_B = 1.3            # peso in più ai candidati indicati dai segnali del piano B
PRUDENZA_BUDGET = 0.5           # col segnale "prudenza" il budget delle offerte si dimezza
TIPI_CAMBIO_MIX = ("pmi_consumatrice", "famiglia_consumatrice")   # spinti dal segnale "cambio_mix"
DECADIMENTO_TIPO = 0.95         # rendimenti decrescenti: ogni offerta in più allo stesso tipo vale il 5% in meno

# ---- stima dell'energia di un candidato ----
KWP_SCONTO = 0.8                # i kWp dichiarati sono gonfiati come nel codice della manche 1
FRAZIONE_IMMESSA_ALTRO = 0.6    # quota di produzione immessa per un tipo che non è in mercato.FRAZIONE_IMMESSA
PRELIEVO_DEI_PRODUTTORI = 0.6   # chi ha un impianto preleva questa quota del consumo (il resto è autoconsumo)
INDUSTRIA = "piccola_industria"

# ---- varie ----
GIORNI_MESE = 30.4                    # giorni medi di un mese
PERMANENZA_MAX_EUR_MESE = 50          # tetto di plausibilità del premio di permanenza
RAPPORTO_SENZA_CONCORRENTI = 2.0      # libero, nessun concorrente che paghi: il nostro listino vale "il doppio"
RAPPORTO_ORIGINE_A_ZERO = 10.0        # in un'altra CER che non gli paga nulla: vantaggio larghissimo
RAPPORTO_MAX_NEL_DIARIO = 99.0        # il rapporto scritto nel diario è limitato a questo valore
VALORE_TRASCURABILE_EUR = 1e-9        # sotto questo un valore in euro conta come zero
TURNI_CONFRONTO_TAGLIO = 2            # un taglio si misura contro il massimo degli ultimi due turni
TURNI_MEMORIA_LISTINI = 3             # i valori dei listini altrui si ricordano per questi turni
TURNI_MEMORIA_OFFERTE = 4             # le offerte fatte si ricordano per questi turni

_memoria_locale: dict = {}  # memoria se ctx non porta "stato"


# ------------------------------------------------------------------ strumenti

def _gruppo(tipo: str) -> str:
    """Il gruppo del tipo: "famiglia", "industria" o "azienda" (PMI e produttori). Ogni gruppo ha le sue regole
    di bonus e di accettazione."""
    if tipo.startswith("famiglia"):
        return "famiglia"
    return "industria" if tipo == INDUSTRIA else "azienda"


def _limite(obs: dict, ctx: dict, chiave: str, default):
    """Un limite della partita: prima da ctx["limiti"] (uniti a match_start), poi da obs["limits"]."""
    limite_letto = come_dict(ctx.get("limiti")).get(chiave)
    if limite_letto is None:
        limite_letto = come_dict(obs.get("limits")).get(chiave)
    return default if limite_letto is None else limite_letto


def _memoria(ctx: dict) -> dict:
    """La memoria della partita (ctx["stato"]) o, se manca, una memoria del processo."""
    stato_partita = ctx.get("stato")
    return stato_partita if isinstance(stato_partita, dict) else _memoria_locale


# ------------------------------------------------------------------ accettazione

def p_fascia_bonus(bonus: float) -> float:
    """Probabilità misurata che un'azienda di un'altra CER accetti un bonus di `bonus` euro (FASCE_BONUS)."""
    for bonus_sotto_eur, probabilita in FASCE_BONUS:
        if bonus < bonus_sotto_eur:
            return probabilita
    return FASCE_BONUS[-1][1]


def _accettazione_libero(tipo: str, gruppo: str, bonus: float, rapporto_migliore: float | None) -> float:
    """Candidato libero: accettazione di tabella per tipo, piena solo col bonus pieno, ridotta se il nostro
    listino vale meno del miglior concorrente."""
    bonus_pieno = BONUS_FAMIGLIA if gruppo == "famiglia" else BONUS_PIENO_AZIENDE_LIBERE
    quota_bonus = min(1.0, max(bonus, 0.0) / bonus_pieno)
    probabilita = P_LIBERO.get(tipo, P_LIBERO_ALTRO) * (QUOTA_P_SENZA_BONUS + QUOTA_P_COL_BONUS * quota_bonus)
    if rapporto_migliore is not None and rapporto_migliore < 1.0:
        probabilita *= PENALITA_SOTTO_IL_MIGLIORE
    return min(probabilita, P_MAX)


def accettazione(tipo: str, libero: bool, bonus: float, rapporto: float, soglia: float,
                 fiducia_origine: float | None = None, taglio_origine: bool = False,
                 rapporto_migliore: float | None = None) -> float:
    """Probabilità (0-0,95) che il candidato accetti un'offerta con `bonus` euro.
    rapporto = nostro valore / valore della sua CER (per chi sta in un'altra CER): sotto 1 non accetta nessuno,
    sotto `soglia` non accettano le aziende. rapporto_migliore = nostro valore / miglior concorrente (per i
    liberi). fiducia_origine e taglio_origine dicono se la sua CER è in difficoltà (fiducia bassa, listino appena
    tagliato): in quel caso accetta più volentieri."""
    gruppo = _gruppo(tipo)
    if libero:
        return _accettazione_libero(tipo, gruppo, bonus, rapporto_migliore)
    if rapporto < 1.0:
        return 0.0  # prima il listino: col nostro che vale meno non è mai stata accettata un'offerta
    if gruppo == "famiglia":
        probabilita = P_FAMIGLIA_ALTRA_CER * (1.0 if rapporto >= soglia else PENALITA_FAMIGLIA_SOTTO_SOGLIA)
    else:
        if rapporto < soglia:
            return 0.0
        probabilita = p_fascia_bonus(bonus)
    if fiducia_origine is not None and fiducia_origine < FIDUCIA_CRISI:
        probabilita = max(probabilita, P_DA_CER_IN_CRISI)   # da CER con fiducia sotto 0,30: 7 industrie su 7
    elif (fiducia_origine is not None and fiducia_origine < FIDUCIA_BASSA) or taglio_origine:
        probabilita = probabilita + (1 - probabilita) * RECUPERO_ORIGINE_DEBOLE
    return min(probabilita, P_MAX)


# ------------------------------------------------------------------ energia del candidato e listini altrui

def _kwh_candidato(candidato: dict, analisi: Analisi, solare: list[float],
                   profili: dict) -> tuple[list[float], list[float]]:
    """kWh immessi e prelevati dal candidato nel turno, per fascia, stimati dalle sue dichiarazioni.
    Immissione: kWp dichiarati (scontati) × sole previsto per fascia × rendimento × quota immessa del tipo.
    Prelievo: consumo annuo dichiarato (scontato per tipo) riportato ai giorni del turno e distribuito con la
    forma di consumo dei nostri membri dello stesso tipo (`profili`); i produttori ne prelevano solo una parte."""
    tipo = candidato["tipo"]
    produttore = tipo in PRODUTTORI and candidato["kwp"] > 0
    immissione_kwh = [0.0] * FASCE
    if produttore:
        kwp = candidato["kwp"] * KWP_SCONTO
        frazione_immessa = mercato.FRAZIONE_IMMESSA.get(tipo, FRAZIONE_IMMESSA_ALTRO)
        immissione_kwh = [kwp * solare[fascia] * mercato.PR_FOTOVOLTAICO * frazione_immessa
                          for fascia in range(FASCE)]
    sconto = valore.SCONTO_DICHIARAZIONI.get(tipo, valore.SCONTO_DICHIARAZIONI_ALTRO)
    consumo_turno_kwh = candidato["consumo_kwh"] * sconto * analisi.giorni / 365
    forma_consumo = profili.get(tipo, mercato.PROFILO_CONSUMO)
    quota_prelevata = PRELIEVO_DEI_PRODUTTORI if produttore else 1.0
    prelievo_kwh = [consumo_turno_kwh * forma_consumo[fascia] * quota_prelevata for fascia in range(FASCE)]
    return immissione_kwh, prelievo_kwh


def _valore_di_riferimento(listino: dict) -> float:
    """Valore di un listino per un profilo di riferimento (impresa e famiglia, consumo e immissione piatti):
    serve solo a riconoscere i tagli di una CER da un turno all'altro."""
    voci = [listino[categoria][canale][fascia]
            for categoria in CATEGORIE for canale in CANALI for fascia in range(FASCE)]
    return sum(voci)


def _cer_con_taglio(concorrenti: dict, tick: int, memoria: dict) -> set[str]:
    """CER che negli ultimi due turni hanno tagliato il valore del listino di oltre TAGLIO_LISTINO.
    Aggiorna in memoria ("D_rif_listini") il valore di riferimento di ogni listino in questo turno."""
    valori_per_cer = memoria.setdefault("D_rif_listini", {})
    con_taglio = set()
    for id_cer, (listino_cer, _) in concorrenti.items():
        valori_per_turno = valori_per_cer.setdefault(id_cer, {})
        valore_oggi = _valore_di_riferimento(listino_cer)
        valori_recenti = [valore_passato for turno, valore_passato in valori_per_turno.items()
                          if tick - TURNI_CONFRONTO_TAGLIO <= int(turno) < tick]
        if (valori_recenti and max(valori_recenti) > VALORE_TRASCURABILE_EUR
                and valore_oggi < (1 - TAGLIO_LISTINO) * max(valori_recenti)):
            con_taglio.add(id_cer)
        valori_per_turno[str(tick)] = valore_oggi
        for turno in [turno for turno in valori_per_turno if int(turno) < tick - TURNI_MEMORIA_LISTINI]:
            del valori_per_turno[turno]
    return con_taglio


def _fiducia_delle_cer(obs: dict) -> dict[str, float]:
    """id della CER -> fiducia (0-1) letta dal mercato; le CER senza il campo non compaiono."""
    fiducia = {}
    for cer in come_lista(come_dict(obs.get("market")).get("cers")):
        cer = come_dict(cer)
        if isinstance(cer.get("id"), str) and "fiducia" in cer:
            fiducia[cer["id"]] = numero(cer.get("fiducia"), 0, 1, FIDUCIA_SE_ILLEGGIBILE)
    return fiducia


# ------------------------------------------------------------------ ciò che vale per tutto il turno

@dataclass(frozen=True)
class _Turno:
    """Ciò che serve a valutare un candidato e non cambia da un candidato all'altro."""
    analisi: Analisi
    listino: dict                  # il nostro listino del turno
    par: dict
    cfg: config.Config
    nostro_id: object              # id della nostra CER
    inizio: date                   # primo giorno del turno (date.min se l'osservazione non lo porta)
    fine: date | None              # ultimo giorno della partita
    contesto_valore: dict          # contesto per valore.in_avanti (calendario, turno, tariffa)
    giorni_rimasti: float          # dal primo giorno del turno a fine partita
    mesi_rimasti: float
    mesi_turno: float
    saldi_con_rata: float          # rate del bonus pagate nei prossimi due saldi (meno se la partita finisce)
    solare: list[float]            # sole previsto nel turno per fascia (kWh per kWp prima del rendimento)
    profili_consumo: dict          # tipo -> forma del prelievo per fascia dei nostri membri di quel tipo
    concorrenti: dict              # id CER -> (listino, permanenza €/mese per categoria)
    fiducia: dict                  # id CER -> fiducia
    cer_con_taglio: set            # CER che hanno appena tagliato il listino
    permanenza_eur_mese: float     # il nostro premio di permanenza
    bonus_max_eur: float           # limite della partita
    max_offerte: int               # limite della partita
    piano_b: list                  # segnali del piano B attivi
    livello_semaforo: object       # livello del semaforo di cassa (None se manca)
    budget_eur: float              # quanto le offerte possono pesare sui prossimi due saldi
    registro: dict                 # registro delle persone già viste (dalla storia)
    id_membri: set                 # chi è già nostro membro


def _prepara_turno(analisi: Analisi, obs: dict, membri: list, listino: dict, par: dict, budget: float,
                   ctx: dict, cfg: config.Config, tick: int, memoria: dict) -> _Turno:
    """Legge dall'osservazione e dal contesto tutto ciò che serve a valutare i candidati del turno."""
    inizio = data(obs.get("tick_start")) or date.min
    nostro_id = come_dict(obs.get("cer")).get("id")
    contesto_valore = {"match_start": ctx.get("match_start"), "tick_start": str(obs.get("tick_start") or "")[:10],
                       "tick": tick, "n_ticks": obs.get("n_ticks"), "tariffa": getattr(analisi, "tariffa", None)}
    fine = (valore.fine_partita(contesto_valore, inizio if inizio != date.min else None)
            or data(obs.get("tick_end")))
    giorni_rimasti = max(((fine - inizio).days + 1) if fine and inizio != date.min else analisi.giorni, 1.0)
    mesi_rimasti = giorni_rimasti / GIORNI_MESE
    mesi_turno = analisi.giorni / GIORNI_MESE
    saldi_con_rata = min(SALDI_NEL_BUDGET, max(1.0, mesi_rimasti))   # rate del bonus pagate nei prossimi due saldi

    solare = mercato.solare_fasce(obs)
    if sum(solare) <= 0:   # nessuna previsione: il sole che hanno visto i nostri impianti nel turno prima
        solare = [kwh_per_kwp * analisi.giorni for kwh_per_kwp in analisi.kwh_per_kwp_giorno]
    profili_consumo = mercato.profili_tipo(analisi, membri)
    concorrenti = {id_cer: (listino_cer, permanenza_cer)
                   for id_cer, listino_cer, permanenza_cer in mercato.listini_concorrenti(obs, nostro_id)}
    fiducia = _fiducia_delle_cer(obs)
    cer_con_taglio = _cer_con_taglio(concorrenti, tick, memoria)

    permanenza_eur_mese = numero(par.get("permanenza_eur_mese"), 0, PERMANENZA_MAX_EUR_MESE)
    bonus_max_eur = numero(_limite(obs, ctx, "bonus_max_eur", 0.0))
    max_offerte = int(numero(_limite(obs, ctx, "max_offerte", 0)))
    piano_b = [segnale for segnale in come_lista(come_dict(ctx.get("segnali")).get("piano_b"))
               if isinstance(segnale, str)]
    livello_semaforo = come_dict(ctx.get("semaforo")).get("livello")
    if "prudenza" in piano_b:
        budget = budget * PRUDENZA_BUDGET
    budget_eur = max(0.0, numero(budget))
    registro = come_dict(ctx.get("registro"))
    id_membri = {membro["id"] for membro in analisi.membri}

    return _Turno(
        analisi=analisi, listino=listino, par=par, cfg=cfg, nostro_id=nostro_id, inizio=inizio, fine=fine,
        contesto_valore=contesto_valore, giorni_rimasti=giorni_rimasti, mesi_rimasti=mesi_rimasti,
        mesi_turno=mesi_turno, saldi_con_rata=saldi_con_rata, solare=solare, profili_consumo=profili_consumo,
        concorrenti=concorrenti, fiducia=fiducia, cer_con_taglio=cer_con_taglio,
        permanenza_eur_mese=permanenza_eur_mese, bonus_max_eur=bonus_max_eur, max_offerte=max_offerte,
        piano_b=piano_b, livello_semaforo=livello_semaforo, budget_eur=budget_eur, registro=registro,
        id_membri=id_membri)


# ------------------------------------------------------------------ valutazione di un candidato

@dataclass(frozen=True)
class _Confronto:
    """Il nostro listino contro quelli delle altre CER, sul profilo del candidato."""
    premio_turno_eur: float            # premi che il nostro listino gli paga nel turno
    rapporto: float                    # nostro valore / valore della sua CER (1 per i liberi)
    rapporto_migliore: float | None    # nostro valore / miglior concorrente (solo per i liberi)
    fiducia_origine: float | None      # fiducia della sua CER (None per i liberi o se non si conosce)
    taglio_origine: bool               # la sua CER ha appena tagliato il listino


@dataclass(frozen=True)
class _Conti:
    """Quanto il candidato porta e quanto costa da questo turno a fine partita, bonus escluso (€)."""
    incentivo_eur: float               # incentivo lordo che porta (valore.in_avanti)
    per_periodo_eur: list              # lo stesso incentivo, turno per turno
    premio_resto_eur: float            # premi del nostro listino
    permanenza_resto_eur: float        # premi di permanenza
    spazio_eur: float                  # bonus che sta ancora sotto QUOTA_MAX_AL_MEMBRO dell'incentivo
    margine_lordo_eur: float           # incentivo − premi − permanenza − gestione + quota d'ingresso


def _motivo_non_contattabile(candidato: dict, turno: _Turno) -> str | None:
    """Perché al candidato non si può proprio fare un'offerta (chiave di `scartati`), None se si può."""
    if candidato["id"] in turno.id_membri or candidato["cer_attuale"] == turno.nostro_id:
        return "membri"
    libero_dal = data(candidato["libero_dal"])
    if libero_dal and turno.inizio != date.min and libero_dal > turno.inizio:
        return "bloccati"   # ancora vincolato: non contattabile
    in_altra_cer = bool(candidato["cer_attuale"])
    if in_altra_cer and not turno.par.get("altre_cer", True):
        return "altre_cer"
    return None


def _confronta_listini(candidato: dict, immissione_kwh: list[float], prelievo_kwh: list[float],
                       turno: _Turno) -> _Confronto:
    """Valore nel turno (premi del listino più permanenza) del nostro listino e di quelli delle altre CER
    sull'energia del candidato."""
    categoria = candidato["categoria"]
    premio_turno_eur = mercato.valore_listino(turno.listino, categoria, immissione_kwh, prelievo_kwh)
    valore_nostro = premio_turno_eur + turno.permanenza_eur_mese * turno.mesi_turno
    valore_per_cer = {
        id_cer: (mercato.valore_listino(listino_cer, categoria, immissione_kwh, prelievo_kwh)
                 + permanenza_cer[categoria] * turno.mesi_turno)
        for id_cer, (listino_cer, permanenza_cer) in turno.concorrenti.items()}
    valore_migliore = max(valore_per_cer.values(), default=0.0)

    origine = candidato["cer_attuale"]
    if not origine:   # libero: conta il miglior concorrente
        if valore_migliore > VALORE_TRASCURABILE_EUR:
            rapporto_migliore = valore_nostro / valore_migliore
        else:
            rapporto_migliore = RAPPORTO_SENZA_CONCORRENTI if valore_nostro > 0 else 1.0
        return _Confronto(premio_turno_eur, 1.0, rapporto_migliore, None, False)

    valore_origine = valore_per_cer.get(origine, valore_migliore)   # CER sconosciuta: il miglior concorrente
    if valore_origine > VALORE_TRASCURABILE_EUR:
        rapporto = valore_nostro / valore_origine
    else:
        rapporto = RAPPORTO_ORIGINE_A_ZERO if valore_nostro > VALORE_TRASCURABILE_EUR else 1.0
    return _Confronto(premio_turno_eur, rapporto, None, turno.fiducia.get(origine), origine in turno.cer_con_taglio)


def _conti_fino_a_fine_partita(candidato: dict, immissione_kwh: list[float], premio_turno_eur: float,
                               turno: _Turno) -> _Conti:
    """Incentivo che il candidato porta e premi che gli pagheremmo da qui a fine partita."""
    analisi, cfg = turno.analisi, turno.cfg
    profilo = {"tipo": candidato["tipo"], "kwp": candidato["kwp"], "consumo_kwh": candidato["consumo_kwh"],
               "batteria_kwh": candidato["batteria_kwh"], "dal": turno.contesto_valore["tick_start"]}
    valore_in_avanti = valore.in_avanti(profilo, turno.contesto_valore)
    incentivo_eur = valore_in_avanti["incentivo_eur"]
    # premi nel resto della partita: prelievo costante, immissione che segue il sole delle stagioni
    prezzi_immissione = turno.listino[candidato["categoria"]]["immissione"]
    premio_immissione_eur = sum(prezzi_immissione[fascia] * immissione_kwh[fascia] for fascia in range(FASCE))
    premio_resto_eur = ((premio_turno_eur - premio_immissione_eur) * turno.giorni_rimasti / max(analisi.giorni, 1.0)
                        + premio_immissione_eur * valore.sole_resto(turno.inizio, turno.fine, analisi.giorni))
    permanenza_resto_eur = turno.permanenza_eur_mese * turno.mesi_rimasti
    gestione_resto_eur = cfg.GESTIONE_MEMBRO_MESE * turno.mesi_rimasti
    tetto_al_membro_eur = cfg.QUOTA_MAX_AL_MEMBRO * incentivo_eur
    spazio_eur = tetto_al_membro_eur - premio_resto_eur - permanenza_resto_eur
    margine_lordo_eur = (incentivo_eur - premio_resto_eur - permanenza_resto_eur - gestione_resto_eur
                         + cfg.QUOTA_INGRESSO_EUR)
    return _Conti(incentivo_eur, valore_in_avanti["per_periodo"], premio_resto_eur, permanenza_resto_eur,
                  spazio_eur, margine_lordo_eur)


def _bonus_da_offrire(gruppo: str, conti: _Conti, turno: _Turno) -> tuple[float, float]:
    """(bonus da offrire, bonus minimo sotto cui l'offerta non parte), in euro.
    Famiglie 20 €, industrie (e tutte le aziende col segnale "rilancio") il massimo, le altre aziende il
    riferimento o una quota del margine; poi i due tetti: soglia di convenienza e metà del margine."""
    bonus_max = turno.bonus_max_eur
    if gruppo == "famiglia":
        bonus, minimo = min(BONUS_FAMIGLIA, bonus_max), min(BONUS_MIN_FAMIGLIA, bonus_max)
    elif gruppo == "industria" or "rilancio" in turno.piano_b:
        bonus, minimo = bonus_max, min(BONUS_MIN_AZIENDE, bonus_max)
    else:
        bonus = min(bonus_max, max(BONUS_RIF_AZIENDE, QUOTA_BONUS_MARGINE * conti.margine_lordo_eur))
        minimo = min(BONUS_MIN_AZIENDE, bonus_max)
    bonus = min(bonus, conti.spazio_eur)                                    # soglia di convenienza (65%)
    if gruppo != "famiglia":
        bonus = min(bonus, BONUS_SU_MARGINE_MAX * conti.margine_lordo_eur)  # rientra nel resto della partita
    bonus = math.floor(bonus * 100 + 1e-6) / 100                            # al centesimo, per difetto
    return bonus, minimo


def _fermata_dal_semaforo(bonus: float, rate_due_saldi_eur: float, confronto: _Confronto, conti: _Conti,
                          turno: _Turno) -> bool:
    """Vero se il semaforo di cassa non permette l'offerta. Arancione e rosso: solo offerte che si pagano da sole
    (bonus entro la quota d'ingresso). Giallo: anche quelle che rientrano entro due saldi."""
    quota_ingresso = turno.cfg.QUOTA_INGRESSO_EUR
    effetto_cassa_eur = rate_due_saldi_eur - quota_ingresso   # se accetta: due rate meno la quota d'ingresso
    if turno.livello_semaforo in ("arancione", "rosso") and bonus > quota_ingresso:
        return True
    if turno.livello_semaforo == "giallo" and effetto_cassa_eur > 0:
        # rientra entro due saldi? acconto del suo incentivo nei prossimi due mesi meno i suoi premi
        turni_in_due_saldi = max(1, int(round(GIORNI_DUE_SALDI / max(turno.analisi.giorni, 1.0))))
        incentivo_due_saldi = sum(conti.per_periodo_eur[:turni_in_due_saldi])
        rientro_eur = (turno.cfg.QUOTA_ACCONTO * incentivo_due_saldi
                       - confronto.premio_turno_eur * turni_in_due_saldi)
        if effetto_cassa_eur > rientro_eur:
            return True
    return False


def _peso_piano_b(candidato: dict, confronto: _Confronto, turno: _Turno) -> float:
    """Moltiplicatore del valore atteso per i candidati che i segnali del piano B chiedono di spingere:
    "seconda_finestra" chi viene da una CER in difficoltà o ci conosce già, "cambio_mix" i consumatori."""
    peso = 1.0
    origine_debole = ((confronto.fiducia_origine is not None and confronto.fiducia_origine < FIDUCIA_BASSA)
                      or confronto.taglio_origine)
    if "seconda_finestra" in turno.piano_b:
        gia_visto = come_dict(turno.registro.get(candidato["id"]))
        if origine_debole or come_lista(gia_visto.get("offerte")) or gia_visto.get("cer") == turno.nostro_id:
            peso *= SPINTA_PIANO_B
    if "cambio_mix" in turno.piano_b and candidato["tipo"] in TIPI_CAMBIO_MIX:
        peso *= SPINTA_PIANO_B
    return peso


def _valuta_candidato(candidato: dict, turno: _Turno) -> tuple[dict | None, str | None]:
    """(voce, None) se al candidato conviene fare un'offerta, altrimenti (None, motivo dello scarto).
    La voce porta bonus, probabilità di accettazione, costo nel budget e valore atteso (p × margine × peso)."""
    motivo = _motivo_non_contattabile(candidato, turno)
    if motivo:
        return None, motivo
    tipo, gruppo = candidato["tipo"], _gruppo(candidato["tipo"])
    libero = not candidato["cer_attuale"]
    soglia_vantaggio = turno.cfg.SOGLIA_VANTAGGIO
    quota_ingresso = turno.cfg.QUOTA_INGRESSO_EUR

    # prima il listino: a chi sta in un'altra CER il nostro deve valere di più
    immissione_kwh, prelievo_kwh = _kwh_candidato(candidato, turno.analisi, turno.solare, turno.profili_consumo)
    confronto = _confronta_listini(candidato, immissione_kwh, prelievo_kwh, turno)
    if not libero:
        if confronto.rapporto < 1.0:
            return None, "listino_sotto"
        if gruppo != "famiglia" and confronto.rapporto < soglia_vantaggio:
            return None, "soglia_vantaggio"

    # poi il bonus, dentro la soglia di convenienza
    conti = _conti_fino_a_fine_partita(candidato, immissione_kwh, confronto.premio_turno_eur, turno)
    bonus, bonus_minimo = _bonus_da_offrire(gruppo, conti, turno)
    if bonus < bonus_minimo or bonus <= 0:
        return None, "oltre_tetto" if conti.spazio_eur < bonus_minimo else "senza_margine"
    margine_eur = conti.margine_lordo_eur - bonus
    if margine_eur <= 0:
        return None, "senza_margine"

    probabilita = accettazione(tipo, libero, bonus, confronto.rapporto, soglia_vantaggio,
                               confronto.fiducia_origine, confronto.taglio_origine, confronto.rapporto_migliore)
    if probabilita <= 0:
        return None, "listino_sotto"
    rate_due_saldi_eur = bonus * turno.saldi_con_rata / RATE_DEL_BONUS
    if _fermata_dal_semaforo(bonus, rate_due_saldi_eur, confronto, conti, turno):
        return None, "semaforo"
    costo_eur = max(COSTO_MIN_EUR,
                    rate_due_saldi_eur * min(1.0, probabilita + PRUDENZA_COSTO) - quota_ingresso * probabilita)

    peso = _peso_piano_b(candidato, confronto, turno)
    incentivo_eur = conti.incentivo_eur
    al_membro_eur = conti.premio_resto_eur + conti.permanenza_resto_eur + bonus
    voce = {"id": candidato["id"], "tipo": tipo, "bonus": bonus, "p": round(probabilita, 3),
            "costo": round(costo_eur, 2), "valore": probabilita * margine_eur * peso,
            "margine": round(margine_eur, 1), "inc": round(incentivo_eur, 1),
            "rapporto": round(min(confronto.rapporto, RAPPORTO_MAX_NEL_DIARIO), 2), "da": candidato["cer_attuale"],
            "quota_al_membro": round(al_membro_eur / incentivo_eur, 3) if incentivo_eur > 0 else None}
    return voce, None


# ------------------------------------------------------------------ scelta e resoconto

def _scegli_entro_budget(voci: list[dict], budget_eur: float, max_offerte: int) -> tuple[list[dict], float]:
    """Tutti gli slot, in ordine di margine atteso, dentro il budget (effetto sui prossimi due saldi).
    Rendimenti decrescenti dentro lo stesso tipo: DECADIMENTO_TIPO per ogni offerta dello stesso tipo già scelta.
    Ordina `voci` sul posto e ritorna (voci scelte nell'ordine di scelta, spesa nel budget)."""
    voci.sort(key=lambda voce: (-voce["valore"], voce["id"]))
    scelte, spesa_eur, scelte_per_tipo = [], 0.0, {}

    def valore_decaduto(voce: dict) -> tuple:
        return voce["valore"] * DECADIMENTO_TIPO ** scelte_per_tipo.get(voce["tipo"], 0), voce["id"]

    rimaste = [voce for voce in voci if voce["valore"] > 0]
    while rimaste and len(scelte) < max_offerte:
        rimaste = [voce for voce in rimaste if spesa_eur + voce["costo"] <= budget_eur + 1e-9]
        if not rimaste:
            break
        migliore = max(rimaste, key=valore_decaduto)
        rimaste.remove(migliore)
        scelte.append(migliore)
        spesa_eur += migliore["costo"]
        scelte_per_tipo[migliore["tipo"]] = scelte_per_tipo.get(migliore["tipo"], 0) + 1
    return scelte, spesa_eur


def _riepilogo_per_tipo(scelte: list[dict]) -> dict:
    """tipo -> {"n": offerte fatte, "attese": accettazioni attese}."""
    per_tipo: dict = {}
    for voce in scelte:
        riepilogo = per_tipo.setdefault(voce["tipo"], {"n": 0, "attese": 0.0})
        riepilogo["n"] += 1
        riepilogo["attese"] = round(riepilogo["attese"] + voce["p"], 2)
    return per_tipo


def _ricorda_offerte(memoria: dict, tick: int, scelte: list[dict]) -> None:
    """Scrive in memoria ("D_offerte") le offerte del turno e dimentica quelle troppo vecchie."""
    offerte_per_turno = memoria.setdefault("D_offerte", {})
    offerte_per_turno[str(tick)] = {
        voce["id"]: {"tipo": voce["tipo"], "bonus": voce["bonus"], "p": voce["p"], "da": voce["da"]}
        for voce in scelte}
    for turno in [turno for turno in offerte_per_turno if int(turno) < tick - TURNI_MEMORIA_OFFERTE]:
        del offerte_per_turno[turno]


def scegli(analisi: Analisi | None, obs: dict, membri: list, listino: dict, par: dict, budget: float,
           ctx: dict) -> tuple[list, dict]:
    """Come offerte.base.scegli, ma sul valore in avanti con soglia di vantaggio e tetto al membro.
    `budget` (€) è quanto le offerte possono pesare sulla cassa dei prossimi due saldi.
    Ritorna (offerte [{"candidate_id", "bonus_eur"}], info per il diario); in caso di errore nessuna offerta."""
    try:
        return _scegli(analisi, obs, membri, listino, par, budget, ctx if isinstance(ctx, dict) else {})
    except Exception as e:  # noqa: BLE001  (un errore qui non deve far perdere il turno)
        log.exception("offerte.scegli fallito")
        return [], {"errore": repr(e)[:200]}


def _scegli(analisi: Analisi | None, obs, membri, listino, par, budget, ctx: dict) -> tuple[list, dict]:
    if analisi is None or not isinstance(listino, dict) or not isinstance(par, dict):
        return [], {"errore": "dati mancanti"}
    cfg = config.da_contesto(ctx)
    obs = come_dict(obs)
    tick = int(numero(obs.get("tick")))
    memoria = _memoria(ctx)
    turno = _prepara_turno(analisi, obs, membri, listino, par, budget, ctx, cfg, tick, memoria)

    candidati = mercato.candidati_puliti(obs)
    aperto = (bool(come_dict(ctx.get("apertura")).get("aperto"))
              or any(candidato["cer_attuale"] for candidato in candidati))
    fase = ctx.get("fase") or ("preparazione" if not aperto else None)

    voci, esclusi_aziende = [], {}
    scartati = {"membri": 0, "bloccati": 0, "altre_cer": 0, "listino_sotto": 0, "soglia_vantaggio": 0,
                "oltre_tetto": 0, "senza_margine": 0, "semaforo": 0}
    for candidato in candidati:
        voce, motivo_scarto = _valuta_candidato(candidato, turno)
        if voce is not None:
            voci.append(voce)
            continue
        scartati[motivo_scarto] += 1
        if _gruppo(candidato["tipo"]) != "famiglia":   # delle aziende scartate il diario tiene anche il motivo
            esclusi_aziende[candidato["id"]] = motivo_scarto

    scelte, spesa_eur = _scegli_entro_budget(voci, turno.budget_eur, turno.max_offerte)

    offerte = [{"candidate_id": voce["id"], "bonus_eur": voce["bonus"]} for voce in scelte]
    per_tipo = _riepilogo_per_tipo(scelte)
    _ricorda_offerte(memoria, tick, scelte)
    info = {"metodo": "margine_atteso", "fase": fase, "aperto": aperto, "valutati": len(voci),
            "scartati": scartati, "budget": round(turno.budget_eur, 2), "spesa_due_saldi": round(spesa_eur, 2),
            "bonus_nominale": round(sum(voce["bonus"] for voce in scelte), 2),
            "accettazione_attesa": round(sum(voce["p"] for voce in scelte), 2), "per_tipo": per_tipo,
            "cer_tagli": sorted(turno.cer_con_taglio), "scelti": scelte, "esclusi_aziende": esclusi_aziende}
    return offerte, info
