"""Strategia della manche finale, passo 0 (piano-manche-finale.md, sezioni 5-8 e 13).

È la manche 1 (politica MANCHE_1) con gli errori noti corretti:
- marginali del listino mediati sugli ultimi tre turni e, dall'apertura del mercato, premio minimo sul prelievo
  8-16 anche dopo un turno di maltempo (MPRE_MIN_GIORNO);
- tetti di spesa sulla cassa vera sopra il pavimento per data (il fido all'apertura), non sulla formula con il
  debito contato due volte; premi mai oltre QUOTA_PREMI_MAX dell'incentivo atteso;
- sociale al 12% puntuale, minimo legale mentre la cassa è sotto zero o c'è il freno, rabbocco all'ultimo turno;
- budget delle offerte dai due conti di cassa di cassa/fido.py (atteso sopra il pavimento, peggiore sopra −5.500 €);
- offerte: veto sotto SOGLIA_VETO volte il listino d'origine, accettazione dalla tabella misurata
  (furto.accettazione), bonus a livelli (industrie 300 €, altre aziende 150 €, famiglie 20 € che si pagano da
  sole), mai oltre metà del margine in avanti; il fido paga solo i bonus delle aziende.
Nessun testo libero (nota, avvisi, motivo) viene letto qui. Ogni politica, se fallisce, ricade su quella della
manche 1 o su "nessuna spesa": il turno non si perde mai.

Parole usate qui: il *pavimento* è la cassa più bassa ammessa in una data (cassa/fido.py); il *freno* è lo stato
in cui la cassa è troppo vicina al fido e si spende il minimo; l'*apertura* sono i primi turni, fino alla data
FRENO_DOPO, in cui si gioca col fido; il mercato è *aperto* da quando le altre CER si muovono (contesto).
"""
from __future__ import annotations

import dataclasses
import logging
from dataclasses import dataclass
from datetime import date

from cer import campana as modulo_campana
from cer import config
from cer.campana import Campana, Voce
from cer.cassa import fido
from cer.cassa.comune import cassa_eur, fido_eur, ultimo_turno
from cer.cassa.previsione import previsione
from cer.comuni import FASCE, come_dict, come_lista, data, limite, numero
from cer.listino import base as listino_base
from cer.listino import pareggio
from cer.mercato import (GESTIONE_PER_MEMBRO, GIORNI_MESE, candidati_puliti, cer_di_origine, costo_listino,
                         e_produttore, energia_candidato, listini_concorrenti, profili_tipo,
                         solare_per_stimare_candidati, valore_listino)
from cer.offerte import furto, ottimizza
from cer.offerte.base import condivisa_in_piu
from cer.osservazione.analisi import FASCE_DI_GIORNO, Analisi
from cer.sociale.minimo import sociale_minimo

log = logging.getLogger("finale")

TURNI_MEDIA = 3            # media dei marginali sugli ultimi tre turni
ORIZZONTE_FINALE = 12      # turni di margine contati per un nuovo membro (manche 1: 6)
PRUDENZA_COSTO = 0.2       # costo atteso di un bonus: bonus × min(1, p + 0,2)
BONUS_SU_MARGINE_MAX = 0.5
INDUSTRIA = "piccola_industria"
QUOTA_PAREGGIO = 0.85      # il pareggio spende fino all'85% dell'incentivo atteso (M2: 71-75% dei casi pari al
#                            rivale contro 54-63% con 0,75)

# ---- tetti di spesa ----
QUOTA_PREMI_COL_FRENO = 0.55          # col freno i premi restano entro il 55% dell'incentivo atteso
PAVIMENTO_D_INVERNO_EUR = -2000       # un pavimento così basso dice che è inverno: si gioca col fido
QUOTA_CASSA_PAREGGIO_INVERNO = 0.15   # d'inverno il pareggio può usare anche il 15% della cassa sopra il pavimento

# ---- rientro del listino nella cassa prevista ----
RISERVA_RIENTRO_MIN = 500.0
RISERVA_RIENTRO_ACCONTO = 0.2
TOLLERANZA_DURA = 1500.0   # oltre il pavimento di tanto si taglia anche il prelievo di giorno delle imprese
MARGINALE_FASCIA_SATURA = 0.5   # sotto questa quota condivisa un kWh immesso in più nella fascia rende poco
SICUREZZA_SCARTO = 1.1     # si toglie il 10% in più di quello che manca
TUTTE_LE_CATEGORIE = "*"
GIRI_RIENTRO = 3
LEVE_MORBIDE = 4           # le prime quattro leve lasciano almeno a metà il prelievo di giorno delle imprese
TAGLI_NEL_DIARIO = 12
EURO_TRASCURABILI = 1e-6
SALDO_MAX_EUR = 1e9        # limite di plausibilità di un saldo previsto

# ---- offerte ----
SPAZIO_APERTURA_KWH = 1e6   # nei primi turni lo spazio di gennaio non limita i consumatori di giorno
MARGINE_MINIMO_EUR = 25.0   # margine in avanti sotto cui un candidato non vale un'offerta
KWH_MINIMI_IN_AVANTI = 1
RAPPORTO_SENZA_CONFRONTO = 10.0   # la CER d'origine non paga nulla (o non si conosce): nessun rischio di veto
COSTO_OFFERTA_GRATIS_EUR = 0.01   # un'offerta pagata dalla quota d'ingresso non consuma budget

# Piani del turno (piano, sezione 10): tutti rispettano pavimento, freno e rientro; cambia solo come si divide
# la spesa. Senza LLM gioca "equilibrio" (i valori sopra, verificati sui replay). Lo stratega ne sceglie uno.
# budget: quota del budget delle offerte che la cassa regge; pareggio: quota dell'incentivo atteso spesa in premi
# per pareggiare i rivali; bonus_margine: quota del margine in avanti di un candidato che può andare in bonus.
PIANI = {
    "equilibrio": {"budget": 1.0, "pareggio": QUOTA_PAREGGIO, "bonus_margine": BONUS_SU_MARGINE_MAX},
    "difesa": {"budget": 0.75, "pareggio": 0.95, "bonus_margine": BONUS_SU_MARGINE_MAX},  # più listino, meno offerte
    "presa": {"budget": 1.0, "pareggio": 0.75, "bonus_margine": 0.8},                     # più bonus, listino più magro
    "prudente": {"budget": 0.4, "pareggio": 0.70, "bonus_margine": 0.3},                  # cassa prima di tutto
}
PIANO_BASE = "equilibrio"
RABBOCCO_MARGINE_EUR = 5000.0   # all'ultimo turno il sociale oltre il 12% prende solo la cassa sopra questa soglia
# Vincoli dell'utente (20/12): in apertura aggressivi come in manche 1, poi produttori e consumatori insieme.
# Lo stratega non può tradirli: il codice li applica a ogni decisione, qualunque piano arrivi.
PIANI_APERTURA = ("equilibrio", "presa")             # fino a FRENO_DOPO (fido in uso): mai offerte ridotte
PIANI_DOPO = ("equilibrio", "presa", "difesa")        # prudente solo con rischio di cassa vero
RISCHIO_MARGINE_EUR = 1000.0                          # cassa prevista ai saldi a meno di 1.000 € dal pavimento


# ------------------------------------------------------------------ piani e stato del turno

def rischio_cassa(obs, ctx) -> bool:
    """Freno attivo, cassa di oggi o cassa base prevista ai prossimi saldi (ultimo calcolo) vicina al pavimento."""
    try:
        if fido.freno(obs, ctx):
            return True
        oggi = data(come_dict(obs).get("tick_start"))
        fido_lim = -fido_eur(obs, ctx)
        if cassa_eur(obs) - max(fido_lim, fido.pavimento(ctx, oggi)) < RISCHIO_MARGINE_EUR:
            return True
        margine_per_turno = _memoria(ctx).get("margine_saldi") or {}
        tick = int(numero(come_dict(obs).get("tick")))
        ultimo_margine = [margine_per_turno[turno] for turno in sorted(margine_per_turno) if turno < tick][-1:]
        return bool(ultimo_margine and ultimo_margine[0] < RISCHIO_MARGINE_EUR)
    except Exception:  # noqa: BLE001
        log.exception("finale: rischio di cassa non calcolato")
        return False


def piani_ammessi(obs, ctx) -> tuple[str, ...]:
    """I piani fra cui lo stratega può scegliere in questo turno."""
    oggi = data(come_dict(obs).get("tick_start"))
    if not fido.dopo_freno(ctx, oggi):
        return PIANI_APERTURA
    return PIANI_DOPO + (("prudente",) if rischio_cassa(obs, ctx) else ())


def vincola_piano(par: dict, obs, ctx) -> dict:
    """Riporta a "equilibrio" un piano non ammesso in questo turno (anche se riusato da un turno prima)."""
    nome = par.get("piano")
    if nome in piani_ammessi(obs, ctx):
        return par
    if nome not in (None, PIANO_BASE):
        log.info("finale: piano %s non ammesso al turno %s, gioco %s", nome, come_dict(obs).get("tick"), PIANO_BASE)
    return {**par, "piano": PIANO_BASE}


def piano(par) -> dict:
    """Le quote del piano scritto nei parametri (quelle di PIANO_BASE se manca o non esiste)."""
    nome = come_dict(par).get("piano")
    return PIANI.get(nome if isinstance(nome, str) else "", PIANI[PIANO_BASE])


def stato(ctx) -> dict:
    """ctx["finale"]: quello che le politiche si passano nel turno (budget, freno, premi al giorno)."""
    if not isinstance(ctx, dict):
        return {}
    stato_del_turno = ctx.get("finale")
    if not isinstance(stato_del_turno, dict):
        stato_del_turno = ctx["finale"] = {}
    return stato_del_turno


def _memoria(ctx) -> dict:
    """ctx["stato"]["finale"]: quello che la strategia ricorda da un turno all'altro (marginali, margine della
    cassa ai saldi, offerte attese). Senza uno stato nel contesto, un dizionario a perdere."""
    stato_agente = come_dict(ctx).get("stato")
    if not isinstance(stato_agente, dict):
        return {}
    memoria = stato_agente.get("finale")
    if not isinstance(memoria, dict):
        memoria = stato_agente["finale"] = {"marginali": {}}
    return memoria


def mercato_aperto(ctx) -> bool:
    return bool(come_dict(come_dict(ctx).get("apertura")).get("aperto"))


def _permanenza_per_categoria(par) -> dict:
    """La nostra permanenza in €/mese per categoria (alle imprese quella dei privati, se non è data a parte)."""
    return {"non_impresa": par["permanenza_eur_mese"],
            "impresa": par.get("permanenza_imprese_eur_mese", par["permanenza_eur_mese"])}


# ------------------------------------------------------------------ marginali del listino

def marginali(analisi: Analisi, obs: dict, ctx: dict | None) -> Analisi:
    """Copia dell'analisi con i valori marginali di immissione e prelievo mediati sugli ultimi TURNI_MEDIA turni
    (togliendo l'oscillazione del meteo di un solo turno) e, dall'apertura del mercato, il marginale del prelievo
    di 8-16 almeno MPRE_MIN_GIORNO. Se qualcosa va storto, l'analisi com'è."""
    try:
        cfg = config.da_contesto(ctx)
        per_turno = _memoria(ctx).setdefault("marginali", {}) if isinstance(ctx, dict) else {}
        tick = int(numero(obs.get("tick")))
        if analisi.ore_osservate > 0:
            per_turno[tick] = (list(analisi.marginale_immissione), list(analisi.marginale_prelievo))
        ultimi = [per_turno[turno] for turno in sorted(per_turno) if turno <= tick][-TURNI_MEDIA:]
        if ultimi:
            marginale_immissione = [sum(immissione[fascia] for immissione, _ in ultimi) / len(ultimi)
                                    for fascia in range(FASCE)]
            marginale_prelievo = [sum(prelievo[fascia] for _, prelievo in ultimi) / len(ultimi)
                                  for fascia in range(FASCE)]
        else:
            marginale_immissione = list(analisi.marginale_immissione)
            marginale_prelievo = list(analisi.marginale_prelievo)
        if mercato_aperto(ctx):
            for fascia in FASCE_DI_GIORNO:
                marginale_prelievo[fascia] = max(marginale_prelievo[fascia], cfg.MPRE_MIN_GIORNO)
        return dataclasses.replace(analisi, marginale_immissione=marginale_immissione,
                                   marginale_prelievo=marginale_prelievo)
    except Exception:  # noqa: BLE001
        log.exception("finale: marginali falliti")
        return analisi


# ------------------------------------------------------------------ listino

def listino_finale(listino, analisi, obs, membri, par, ctx, info) -> None:
    """Calo massimo 25% per voce a turno, nessun limite agli aumenti (come la manche 1)."""
    listino_base.ammorbidisci(listino, obs)


def tetti_finale(listino, analisi: Analisi, obs, membri, par, perm_costo, info, ctx) -> None:
    """Tetti della manche 1 con la cassa vera sopra il pavimento per data al posto del disponibile col debito
    doppio; con il freno la quota scende al 55% dell'incentivo atteso e niente cassa oltre l'entrata. Poi il
    pareggio dei rivali (senza freno) e il rientro nella cassa prevista."""
    cfg = config.da_contesto(ctx)
    oggi = data(obs.get("tick_start"))
    frenato = fido.freno(obs, ctx)
    fido_lim = -fido_eur(obs, ctx)
    sopra_il_pavimento = 0.0 if frenato else max(0.0, cassa_eur(obs) - max(fido_lim, fido.pavimento(ctx, oggi)))
    quota_premi = QUOTA_PREMI_COL_FRENO if frenato else cfg.QUOTA_PREMI_MAX
    listino_base.applica_tetti(listino, analisi, obs, membri, par, perm_costo, info, ctx,
                               disponibile_eur=sopra_il_pavimento, quota_max=quota_premi, imprese_sull_anno=True)
    if not frenato:  # pareggio mirato del miglior rivale sui segmenti che rendono, entro la spesa ammessa
        entrata_attesa = numero(info.get("entrata_attesa"))
        # premi entro la quota del piano sull'incentivo atteso; d'inverno (pavimento sotto zero) anche un po' di cassa
        inverno = fido.pavimento(ctx, oggi) <= PAVIMENTO_D_INVERNO_EUR
        cassa_per_il_pareggio = QUOTA_CASSA_PAREGGIO_INVERNO * sopra_il_pavimento if inverno else 0.0
        spesa_ammessa = max(costo_listino(listino, membri),
                            piano(par)["pareggio"] * entrata_attesa + cassa_per_il_pareggio)
        pareggio.pareggia(listino, analisi, obs, membri, _permanenza_per_categoria(par), spesa_ammessa, info,
                          spesa_imprese_max=max(0.0, numero(info.get("spazio_imprese"))))
    rientro(listino, analisi, obs, membri, ctx, info)
    stato_del_turno = stato(ctx)
    stato_del_turno["freno"] = frenato
    costo = costo_listino(listino, membri)
    stato_del_turno["premi_giorno"] = costo / max(analisi.giorni, 1.0)
    stato_del_turno["quota_imm"] = (sum(listino[m["categoria"]]["immissione"][f] * m["immissione"][f]
                                        for m in membri for f in range(FASCE)) / costo) if costo > EURO_TRASCURABILI else None
    info["freno"] = frenato


@dataclass(frozen=True)
class _Leva:
    """Un taglio possibile del listino: una parte dei prezzi e di quanto, al più, si può abbassarla."""
    categoria: str               # "impresa", "non_impresa" o TUTTE_LE_CATEGORIE
    canale: str
    fasce: tuple[int, ...]
    taglio_massimo: float        # 1 = fino a zero, 0,5 = fino a metà


def _leve_rientro(analisi: Analisi) -> list[_Leva]:
    """Ordine dei tagli (piano, sezione 6): immissione nelle ore sature, poi il resto dell'immissione fino a metà,
    poi il prelievo dei privati, poi il prelievo delle imprese fino a metà, infine tutto."""
    sature = tuple(fascia for fascia in range(FASCE) if analisi.marginale_immissione[fascia] < MARGINALE_FASCIA_SATURA)
    non_sature = tuple(fascia for fascia in range(FASCE) if fascia not in sature)
    tutte = tuple(range(FASCE))
    return [_Leva(TUTTE_LE_CATEGORIE, "immissione", sature, 1.0),
            _Leva(TUTTE_LE_CATEGORIE, "immissione", non_sature, 0.5),
            _Leva("non_impresa", "prelievo", tutte, 0.5),
            _Leva("impresa", "prelievo", tutte, 0.5),
            _Leva(TUTTE_LE_CATEGORIE, "immissione", tutte, 1.0),
            _Leva(TUTTE_LE_CATEGORIE, "prelievo", tutte, 1.0)]


def _costo_leva(listino, membri, leva: _Leva) -> float:
    """€ di premi del turno che cadono sulla parte di listino della leva."""
    return sum(listino[membro["categoria"]][leva.canale][fascia] * membro[leva.canale][fascia] for membro in membri
               if leva.categoria == TUTTE_LE_CATEGORIE or membro["categoria"] == leva.categoria
               for fascia in leva.fasce)


def _taglia(listino, membri, leve: list[_Leva], da_togliere: float, tagli: list) -> float:
    """Abbassa il listino sul posto, una leva dopo l'altra, finché il suo costo è sceso di `da_togliere` €.
    Aggiunge a `tagli` ogni leva usata (categoria, canale, numero di fasce, fattore applicato ai prezzi) e
    ritorna gli € che restano da togliere."""
    for leva in leve:
        if da_togliere <= EURO_TRASCURABILI or not leva.fasce:
            continue
        costo = _costo_leva(listino, membri, leva)
        if costo <= EURO_TRASCURABILI:
            continue
        fattore = max(1.0 - leva.taglio_massimo, 1.0 - da_togliere / costo)
        for categoria in listino:
            if leva.categoria in (TUTTE_LE_CATEGORIE, categoria):
                listino[categoria][leva.canale] = [
                    round(prezzo * fattore, 4) if fascia in leva.fasce else prezzo
                    for fascia, prezzo in enumerate(listino[categoria][leva.canale])]
        da_togliere -= (1.0 - fattore) * costo
        tagli.append((leva.categoria, leva.canale, len(leva.fasce), round(fattore, 3)))
    return da_togliere


def _da_togliere(listino, analisi: Analisi, obs, membri, ctx, con_riserva: bool) -> float:
    """€ di listino del turno da togliere perché i prossimi saldi base previsti restino sopra il pavimento per
    data: più una riserva per l'errore di previsione se con_riserva, meno TOLLERANZA_DURA se no."""
    costo = costo_listino(listino, membri)
    if costo <= EURO_TRASCURABILI:
        return 0.0
    costo_imm = sum(listino[m["categoria"]]["immissione"][f] * m["immissione"][f] for m in membri for f in range(FASCE))
    q_imm = costo_imm / costo
    soc_prev = sociale_minimo(obs) if (cassa_eur(obs) < 0 or fido.freno(obs, ctx)) else None
    cassa_prevista = previsione(obs, ctx, costo / max(analisi.giorni, 1.0), soc_prev, 0.0, quota_imm=q_imm)
    saldi = [saldo for saldo in (come_dict(cassa_prevista).get("saldi") or []) if isinstance(saldo, dict)]
    fido_lim = -fido_eur(obs, ctx)
    margine_peggiore, saldo_peggiore = 0.0, -1
    for indice, saldo in enumerate(saldi):
        if con_riserva:  # margine per l'errore della previsione (misurato fino a 1.500 € a saldo sulla manche 1)
            riserva = max(RISERVA_RIENTRO_MIN, RISERVA_RIENTRO_ACCONTO * numero(saldo.get("acconto")))
        else:
            riserva = -TOLLERANZA_DURA
        cassa_base = numero(saldo.get("base"), -SALDO_MAX_EUR, SALDO_MAX_EUR)
        margine = cassa_base - max(fido_lim, fido.pavimento(ctx, data(saldo.get("data")))) - riserva
        if margine < margine_peggiore:
            margine_peggiore, saldo_peggiore = margine, indice
    if saldo_peggiore < 0:
        return 0.0
    # i premi pagati fino al saldo peggiore: tagliandone la stessa quota su questo turno si copre lo scarto
    premi_fino_al_peggiore = sum(numero(saldo.get("premi")) for saldo in saldi[:saldo_peggiore + 1])
    if premi_fino_al_peggiore <= EURO_TRASCURABILI:
        return 0.0
    return min(1.0, SICUREZZA_SCARTO * -margine_peggiore / premi_fino_al_peggiore) * costo


def rientro(listino, analisi: Analisi, obs, membri, ctx, info, giri: int = GIRI_RIENTRO) -> None:
    """Il listino resta dentro la cassa prevista (scenario base, con il sole stagionale che cala in autunno: la
    prova di cer_05 è finita a −8.980 € per il crollo dell'acconto di novembre). Due livelli:
    - pavimento per data più una riserva: si taglia l'immissione nelle ore sature, poi metà del resto
      dell'immissione, metà del prelievo dei privati e metà di quello delle imprese;
    - solo se la previsione va oltre il pavimento di TOLLERANZA_DURA si taglia tutto il resto.
    Così il premio sul prelievo di giorno delle imprese (che tiene i membri: manche 2) resta almeno a metà."""
    try:
        tagli: list = []
        leve = _leve_rientro(analisi)
        # una volta sola: i tagli a metà non si sommano
        da_togliere = _da_togliere(listino, analisi, obs, membri, ctx, con_riserva=True)
        if da_togliere > EURO_TRASCURABILI:
            _taglia(listino, membri, leve[:LEVE_MORBIDE], da_togliere, tagli)
        for _ in range(giri):
            da_togliere = _da_togliere(listino, analisi, obs, membri, ctx, con_riserva=False)
            if da_togliere <= EURO_TRASCURABILI:
                break
            _taglia(listino, membri, leve, da_togliere, tagli)
        if tagli:
            info["rientro"] = tagli[:TAGLI_NEL_DIARIO]
    except Exception:  # noqa: BLE001
        log.exception("finale: rientro fallito")


def nessun_tetto(listino, analisi, obs, membri, par, ctx, info) -> None:
    """Niente tetto sull'acconto (era il freno della manche 2)."""


# ------------------------------------------------------------------ sociale

def sociale_finale(obs, analisi, par, ctx) -> float:
    """12% puntuale dell'incentivo maturato (QUOTA_SOCIALE_BASE), minimo legale con la cassa sotto zero o col
    freno; all'ultimo turno si versa la cassa oltre RABBOCCO_MARGINE_EUR (5.000 €), purché la cassa prevista dopo
    il saldo di dicembre resti sopra zero (regola dell'utente del 19/12)."""
    minimo = sociale_minimo(obs)
    try:
        cfg = config.da_contesto(ctx)
        da_inizio_anno = come_dict(come_dict(obs.get("cer")).get("year_to_date"))
        cassa = cassa_eur(obs)
        if cassa < 0 or fido.freno(obs, ctx):
            return round(minimo, 2)
        obiettivo_anno = cfg.QUOTA_SOCIALE_BASE * numero(da_inizio_anno.get("incentivo_maturato"))
        puntuale = max(0.0, obiettivo_anno - numero(da_inizio_anno.get("sociale")))
        # mai sotto il minimo, e oltre il minimo solo con la cassa che supera la riserva
        sociale_eur = max(minimo, min(puntuale, cassa - cfg.RISERVA_SOCIALE_EUR))
        if ultimo_turno(obs, ctx):
            # rabbocco solo se in cassa resta molto (scelta dell'utente del 20/12: sociale fisso al 12% nell'anno)
            margine_rabbocco = max(cfg.SOCIALE_ULTIMO_MARGINE_EUR, RABBOCCO_MARGINE_EUR)
            sociale_eur = max(sociale_eur, cassa - margine_rabbocco)
            cassa_prevista = previsione(obs, ctx, stato(ctx).get("premi_giorno"), sociale_eur, 0.0,
                                        quota_imm=stato(ctx).get("quota_imm"))
            dopo_ultimo_saldo = come_dict(cassa_prevista).get("dopo_ultimo_saldo_base")
            if isinstance(dopo_ultimo_saldo, (int, float)) and dopo_ultimo_saldo < 0:
                sociale_eur = max(minimo, sociale_eur + dopo_ultimo_saldo)
        return round(max(minimo, sociale_eur), 2)
    except Exception:  # noqa: BLE001
        log.exception("finale: sociale fallito")
        return round(minimo, 2)


# ------------------------------------------------------------------ budget delle offerte

def _ricorda_margine_ai_saldi(obs, ctx, saldi) -> None:
    """Salva in memoria il margine più stretto della cassa base prevista sul pavimento: lo legge rischio_cassa
    al turno dopo."""
    try:
        fido_lim = -fido_eur(obs, ctx)
        margini = [numero(come_dict(saldo).get("base"), -SALDO_MAX_EUR, SALDO_MAX_EUR)
                   - max(fido_lim, fido.pavimento(ctx, data(come_dict(saldo).get("data"))))
                   for saldo in come_lista(saldi)]
        if margini and isinstance(come_dict(ctx).get("stato"), dict):
            tick = int(numero(obs.get("tick")))
            _memoria(ctx).setdefault("margine_saldi", {})[tick] = round(min(margini), 2)
    except Exception:  # noqa: BLE001
        log.exception("finale: margine dei saldi non salvato")


def budget_finale(obs, analisi: Analisi, par, membri, listino, sociale_eur, perm_costo, ctx) -> float:
    """Costo atteso dei bonus che la cassa regge (scenario atteso sopra il pavimento). Il tetto nominale dello
    scenario peggiore va in ctx["finale"]["budget_peggiore"] (lo usano le offerte e la validazione)."""
    stato_del_turno = stato(ctx)
    costo = costo_listino(listino, membri)
    premi_giorno = costo / max(analisi.giorni, 1.0)
    q_imm = (sum(listino[m["categoria"]]["immissione"][f] * m["immissione"][f]
                 for m in membri for f in range(FASCE)) / costo) if costo > EURO_TRASCURABILI else None
    margini = fido.margini(obs, ctx, premi_giorno, sociale_eur, quota_imm=q_imm)
    quota_del_piano = piano(par)["budget"]   # un piano può solo spendere meno di quanto regge la cassa
    _ricorda_margine_ai_saldi(obs, ctx, margini.get("saldi"))
    stato_del_turno.update({"budget_atteso": margini["atteso"] * quota_del_piano,
                            "budget_peggiore": margini["peggiore"] * quota_del_piano, "freno": margini["freno"],
                            "saldi": margini["saldi"], "sociale": sociale_eur})
    return margini["atteso"] * quota_del_piano


# ------------------------------------------------------------------ offerte

@dataclass
class _TurnoOfferte:
    """Quello che vale per tutti i candidati del turno: si calcola una volta sola."""
    cfg: config.Config
    analisi: Analisi
    par: dict
    listino: dict
    inizio: date
    in_apertura: bool                  # primi turni, col fido in uso
    frenato: bool
    solare: list[float]                # sole previsto per fascia, per stimare l'immissione dei candidati
    forme_consumo: dict                # {tipo: quota del prelievo per fascia}
    nostro_id: object
    concorrenti: dict                  # {id della CER: (listino, permanenza per categoria)}
    fiducie: dict                      # {id della CER: fiducia fra 0 e 1}
    mesi: float                        # durata del turno in mesi
    permanenza_nostra: dict            # €/mese per categoria
    peso_consumatori: float
    turni_contati: int                 # turni di margine contati per un nuovo membro (senza la campana)
    turni_dopo: int                    # turni che restano dopo questo
    valore_kwh: float                  # € che vale un kWh condiviso: tariffa più il peso del punteggio incentivo
    marginale_prelievo: list[float]    # quota condivisa di un kWh prelevato in più, per fascia
    spazio_prelievo: list[float]       # kWh di prelievo in più che la comunità può ancora condividere, per fascia
    campana: Campana | None            # energia condivisa fino a fine partita (None: valore come in manche 1)
    valore_campana: float
    bonus_max: float
    quota_ingresso: float


@dataclass
class _Proposta:
    """Un'offerta possibile a un candidato."""
    id: str
    valore: float                      # kWh condivisi attesi in avanti, pesati
    costo: float                       # € attesi (COSTO_OFFERTA_GRATIS_EUR se la paga la quota d'ingresso)
    uso_per_fascia: list[float]        # kWh condivisi attesi nel turno: immissione per fascia, poi prelievo
    voce_campana: Voce | None
    dettaglio: dict                    # la riga del diario: bonus, tipo, kwh, p, gratis, valore, rapporto


def _campana_del_turno(analisi: Analisi, obs, ctx) -> tuple[Campana | None, float]:
    """(campana, suo valore attuale); (None, 0) se non si riesce a costruirla."""
    try:
        campana = modulo_campana.da_analisi(analisi, obs, ctx)
        return campana, (campana.valore() if campana is not None else 0.0)
    except Exception:  # noqa: BLE001
        log.exception("finale: campana non disponibile, valore della manche 1")
        return None, 0.0


def _prepara_turno(analisi: Analisi, obs, membri, listino, par, info_listino, ctx) -> _TurnoOfferte:
    cfg = config.da_contesto(ctx)
    inizio = data(obs.get("tick_start")) or date.min
    solare = solare_per_stimare_candidati(obs, analisi)
    forme_consumo = profili_tipo(analisi, membri)
    nostro_id = come_dict(obs.get("cer")).get("id")
    concorrenti = {id_cer: (listino_cer, permanenza_cer)
                   for id_cer, listino_cer, permanenza_cer in listini_concorrenti(obs, nostro_id)}
    fiducie = {come_dict(cer).get("id"): numero(come_dict(cer).get("fiducia"), 0, 1, 0.5)
               for cer in (come_dict(obs.get("market")).get("cers") or []) if isinstance(cer, dict)}
    turni_contati = max(min(analisi.turni_rimasti - 1, ORIZZONTE_FINALE), 0)
    bonus_max = numero(limite(obs, "bonus_max_eur", 0.0))
    mesi = analisi.giorni / GIORNI_MESE
    permanenza_nostra = _permanenza_per_categoria(par)
    peso_consumatori = 1.0 if info_listino.get("fase2") else par["peso_consumatori"]
    # campana: valore in avanti di ogni candidato fino a fine partita (se manca, valore della manche 1)
    campana, valore_campana = _campana_del_turno(analisi, obs, ctx)
    turni_dopo = max(analisi.turni_rimasti - 1, 0)
    valore_kwh = analisi.tariffa * (1 + par["peso_incentivo"])

    # primi turni (mercato non ancora aperto, fido in uso): i consumatori di giorno si prendono adesso che costano
    # poco anche se a gennaio il loro prelievo non è ancora condiviso; valgono da aprile (campana, sezione 2)
    marginale_prelievo, spazio_prelievo = list(analisi.marginale_prelievo), list(analisi.spazio_prelievo)
    in_apertura = not fido.dopo_freno(ctx, inizio if inizio != date.min else None)
    if not mercato_aperto(ctx) and in_apertura:
        for fascia in FASCE_DI_GIORNO:
            marginale_prelievo[fascia] = max(marginale_prelievo[fascia], cfg.MPRE_MIN_GIORNO)
            spazio_prelievo[fascia] = max(spazio_prelievo[fascia], SPAZIO_APERTURA_KWH)

    return _TurnoOfferte(
        cfg=cfg, analisi=analisi, par=par, listino=listino, inizio=inizio, in_apertura=in_apertura,
        frenato=bool(stato(ctx).get("freno")), solare=solare, forme_consumo=forme_consumo, nostro_id=nostro_id,
        concorrenti=concorrenti, fiducie=fiducie, mesi=mesi, permanenza_nostra=permanenza_nostra,
        peso_consumatori=peso_consumatori, turni_contati=turni_contati, turni_dopo=turni_dopo,
        valore_kwh=valore_kwh, marginale_prelievo=marginale_prelievo, spazio_prelievo=spazio_prelievo,
        campana=campana, valore_campana=valore_campana, bonus_max=bonus_max,
        quota_ingresso=cfg.QUOTA_INGRESSO_EUR)


def _confronto_coi_rivali(turno: _TurnoOfferte, origine, categoria: str, immissione, prelievo,
                          valore_nostro: float) -> tuple[float, float | None]:
    """(rapporto, rapporto_migliore) fra quello che il candidato prenderebbe da noi nel turno e dai rivali.
    Chi sta in un'altra CER si confronta con quella (rapporto; rapporto_migliore resta None); chi è libero col
    miglior concorrente (rapporto_migliore, None se nessuno paga; rapporto resta al valore senza confronto)."""
    if origine is not None:
        cer_di_adesso = turno.concorrenti.get(origine)
        valore_migliore = max((valore_listino(listino_rivale, categoria, immissione, prelievo)
                               + permanenza_rivale[categoria] * turno.mesi
                               for listino_rivale, permanenza_rivale in turno.concorrenti.values()), default=0.0)
        if cer_di_adesso:
            listino_suo, permanenza_sua = cer_di_adesso
            valore_da_lei = (valore_listino(listino_suo, categoria, immissione, prelievo)
                             + permanenza_sua[categoria] * turno.mesi)
        else:
            valore_da_lei = valore_migliore
        rapporto = valore_nostro / valore_da_lei if valore_da_lei > EURO_TRASCURABILI else RAPPORTO_SENZA_CONFRONTO
        return rapporto, None
    valore_migliore = max((valore_listino(listino_rivale, categoria, immissione, prelievo)
                           + permanenza_rivale[categoria] * turno.mesi
                           for listino_rivale, permanenza_rivale in turno.concorrenti.values()), default=0.0)
    rapporto_migliore = valore_nostro / valore_migliore if valore_migliore > EURO_TRASCURABILI else None
    return RAPPORTO_SENZA_CONFRONTO, rapporto_migliore


def _bonus_livello(tipo: str, bonus_max: float, cfg: config.Config) -> float:
    """Bonus di partenza per tipo di candidato: famiglie, industrie, altre aziende."""
    if tipo.startswith("famiglia"):
        return min(bonus_max, cfg.BONUS_FAMIGLIA_EUR)
    if tipo == INDUSTRIA:
        return min(bonus_max, cfg.BONUS_INDUSTRIA_EUR)
    return min(bonus_max, cfg.BONUS_AZIENDA_EUR)


def _bonus(turno: _TurnoOfferte, tipo: str, margine_in_avanti: float) -> float:
    """Bonus a livelli; alle aziende mai oltre la quota del margine in avanti che il piano concede (ma almeno la
    quota d'ingresso), e col freno solo quello che la quota d'ingresso ripaga."""
    bonus = _bonus_livello(tipo, turno.bonus_max, turno.cfg)
    if not tipo.startswith("famiglia"):
        bonus = min(bonus, max(turno.quota_ingresso, piano(turno.par)["bonus_margine"] * margine_in_avanti))
    if turno.frenato:
        bonus = min(bonus, turno.quota_ingresso)
    return round(bonus, 2)


def _valuta_candidato(candidato: dict, turno: _TurnoOfferte, scartati: dict) -> _Proposta | None:
    """L'offerta che conviene fare al candidato (già libero di muoversi), o None se non conviene: in quel caso
    il motivo viene contato in `scartati`."""
    analisi = turno.analisi
    tipo, categoria = candidato["tipo"], candidato["categoria"]
    immissione, prelievo = energia_candidato(candidato, analisi, turno.solare, turno.forme_consumo)
    condivisa_immissione, condivisa_prelievo = condivisa_in_piu(
        immissione, prelievo, analisi.marginale_immissione, analisi.spazio_immissione,
        turno.marginale_prelievo, turno.spazio_prelievo)
    condivisa = sum(condivisa_immissione) + sum(condivisa_prelievo)   # kWh condivisi in più in un turno
    premio = valore_listino(turno.listino, categoria, immissione, prelievo)
    valore_nostro = premio + turno.permanenza_nostra[categoria] * turno.mesi

    # valore in avanti: come in manche 1 (il margine di un turno per i turni contati) oppure, con la campana,
    # l'energia condivisa in più fino a fine partita
    margine_turno = turno.valore_kwh * condivisa - premio - GESTIONE_PER_MEMBRO
    margine_in_avanti, kwh_in_avanti = margine_turno * turno.turni_contati, condivisa * turno.turni_contati
    immissione_oraria = prelievo_orario = None
    if turno.campana is not None:
        immissione_oraria = modulo_campana.orario(immissione, analisi.giorni)
        prelievo_orario = modulo_campana.orario(prelievo, analisi.giorni)
        kwh_in_avanti = turno.campana.delta(immissione_oraria, prelievo_orario, turno.valore_campana)
        margine_in_avanti = turno.valore_kwh * kwh_in_avanti - (premio + GESTIONE_PER_MEMBRO) * turno.turni_dopo
        condivisa = kwh_in_avanti / max(turno.turni_dopo, 1)
    # in apertura le famiglie (offerta pagata dalla quota d'ingresso) bastano a margine positivo
    margine_minimo = 0.0 if (turno.in_apertura and tipo.startswith("famiglia")) else MARGINE_MINIMO_EUR
    if margine_in_avanti <= margine_minimo or kwh_in_avanti < KWH_MINIMI_IN_AVANTI:
        scartati["senza_valore"] += 1
        return None

    # prima il listino, poi il bonus: chi sta in una CER che gli vale più di noi / 1,2 non riceve offerte
    origine = cer_di_origine(candidato, turno.nostro_id)
    rapporto, rapporto_migliore = _confronto_coi_rivali(turno, origine, categoria, immissione, prelievo, valore_nostro)
    if origine is not None and rapporto < turno.cfg.SOGLIA_VETO:
        scartati["veto"] += 1
        return None
    bonus = _bonus(turno, tipo, margine_in_avanti)
    if bonus <= 0:
        return None
    fiducia_origine = turno.fiducie.get(origine) if origine else None
    p_accetta = furto.accettazione(tipo, origine is None, bonus, rapporto, turno.cfg.SOGLIA_VETO, fiducia_origine,
                                   False, rapporto_migliore)
    if p_accetta <= 0:
        scartati["veto"] += 1
        return None

    peso = 1.0 if (e_produttore(candidato) or turno.campana is not None) else turno.peso_consumatori
    valore = p_accetta * kwh_in_avanti * peso
    gratis = bonus <= turno.quota_ingresso            # si paga con la quota d'ingresso
    costo = COSTO_OFFERTA_GRATIS_EUR if gratis else bonus * min(1.0, p_accetta + PRUDENZA_COSTO)
    voce_campana = None
    if immissione_oraria is not None:
        voce_campana = Voce(immissione_oraria, prelievo_orario, p_accetta, costo, peso)
    return _Proposta(
        id=candidato["id"], valore=valore, costo=costo,
        uso_per_fascia=[p_accetta * kwh for kwh in condivisa_immissione + condivisa_prelievo],
        voce_campana=voce_campana,
        dettaglio={"bonus": bonus, "tipo": tipo, "kwh": round(condivisa), "p": round(p_accetta, 2),
                   "gratis": gratis, "valore": round(valore, 1),
                   "rapporto": round(rapporto, 3) if origine else None})


def _scegli_proposte(proposte: list[_Proposta], turno: _TurnoOfferte, budget_eur: float,
                     max_offerte: int) -> tuple[list[str], str]:
    """(id scelti, metodo): greedy sulla campana se c'è, altrimenti (o se fallisce) lo zaino della manche 1."""
    voci_campana = {proposta.id: proposta.voce_campana for proposta in proposte if proposta.voce_campana is not None}
    if turno.campana is not None and voci_campana:
        try:
            return modulo_campana.scegli_greedy(turno.campana, voci_campana, budget_eur, max_offerte), "campana"
        except Exception:  # noqa: BLE001
            log.exception("finale: greedy sulla campana fallito, zaino della manche 1")
    voci = [(proposta.id, proposta.valore, proposta.costo) for proposta in proposte]
    uso = {proposta.id: proposta.uso_per_fascia for proposta in proposte}
    spazio_libero = turno.analisi.spazio_immissione + turno.spazio_prelievo
    return ottimizza.zaino(voci, budget_eur, max_offerte, uso, spazio_libero)


def _entro_lo_scenario_peggiore(scelti: list[str], dettagli: dict, budget_peggiore: float) -> tuple[list[str], float]:
    """(id tenuti, bonus nominali impegnati): se accettano tutti, i bonus nominali (non gratis) restano entro il
    margine dello scenario peggiore. Si tengono per primi quelli che valgono di più."""
    scelti.sort(key=lambda id_candidato: -dettagli[id_candidato]["valore"])
    tenuti, nominale = [], 0.0
    for id_candidato in scelti:
        dettaglio = dettagli[id_candidato]
        if not dettaglio["gratis"]:
            if nominale + dettaglio["bonus"] > budget_peggiore:
                continue
            nominale += dettaglio["bonus"]
        tenuti.append(id_candidato)
    return tenuti, nominale


def _deficit(campana: Campana | None) -> dict | None:
    if campana is None:
        return None
    try:
        return campana.deficit()
    except Exception:  # noqa: BLE001
        return None


def offerte_finale(analisi: Analisi, obs, membri, listino, par, budget, info_listino, ctx):
    """Offerte del passo 0: valore in avanti dalla campana (o come in manche 1: energia condivisa attesa entro lo
    spazio libero per fascia), veto e accettazione misurati, bonus a livelli, due conti di cassa.
    Ritorna (offerte, info per il diario)."""
    budget_peggiore = numero(stato(ctx).get("budget_peggiore"))
    max_offerte = int(numero(limite(obs, "max_offerte", 0)))
    turno = _prepara_turno(analisi, obs, membri, listino, par, info_listino, ctx)
    gia_membri = {membro["id"] for membro in analisi.membri}

    proposte: list[_Proposta] = []
    scartati = {"bloccati": 0, "veto": 0, "senza_valore": 0}
    for candidato in candidati_puliti(obs):
        if candidato["id"] in gia_membri:
            continue
        libero_dal = data(candidato["libero_dal"])
        if libero_dal and libero_dal > turno.inizio:
            scartati["bloccati"] += 1
            continue
        proposta = _valuta_candidato(candidato, turno, scartati)
        if proposta is not None:
            proposte.append(proposta)
    dettagli = {proposta.id: proposta.dettaglio for proposta in proposte}

    budget_con_le_gratis = budget + COSTO_OFFERTA_GRATIS_EUR * sum(1 for d in dettagli.values() if d["gratis"])   # le gratis non consumano budget
    scelti, metodo = _scegli_proposte(proposte, turno, budget_con_le_gratis, max_offerte)
    tenuti, bonus_nominali = _entro_lo_scenario_peggiore(scelti, dettagli, budget_peggiore)
    offerte = [{"candidate_id": id_candidato, "bonus_eur": dettagli[id_candidato]["bonus"]} for id_candidato in tenuti]
    accettazioni_attese = sum(dettagli[id_candidato]["p"] for id_candidato in tenuti)
    memoria = _memoria(ctx)
    if memoria is not None and isinstance(ctx, dict) and isinstance(ctx.get("stato"), dict):
        # per lo stratega: offerte attese contro accettate al turno dopo (last_tick.offerte)
        tick = int(numero(obs.get("tick")))
        memoria.setdefault("offerte_attese", {})[tick] = {"n": len(tenuti), "attese": round(accettazioni_attese, 1)}
    return offerte, {
        "attese": round(accettazioni_attese, 1), "deficit_campana_kwh": _deficit(turno.campana),
        "kwh_avanti_attesi": round(sum(dettagli[id_candidato]["valore"] for id_candidato in tenuti)),
        "metodo": metodo, "valutati": len(proposte), "scartati": scartati,
        "budget_atteso": round(budget, 2), "budget_peggiore": round(budget_peggiore, 2),
        "bonus_nominali": round(bonus_nominali, 2),
        "scelti": [dict(id=id_candidato, **dettagli[id_candidato]) for id_candidato in tenuti]}


def nessuna_campagna(obs, ctx, budget, offerte) -> list:
    return []
