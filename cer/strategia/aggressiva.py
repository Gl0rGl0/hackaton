"""Strategia aggressiva (STRATEGIA=aggressiva, branch what-if, scritta dopo la challenge).

Parte dalla finale (stessa infrastruttura: contesto, fido, rientro nella cassa prevista, sociale al 12%,
validazione) e cambia quello che nella manche finale ci ha fermati a 85 membri contro i 357 della manche 1
(registrazione m261220-daae3b):

- il budget delle offerte non crolla con la cassa: pavimenti del fido più bassi e più lunghi (PRESET_AGGRESSIVA in
  config.py: −4.500 € fino a maggio, −3.500 € fino ad agosto, poi a scalare fino a zero a novembre), freno solo
  vicino al limite del fido;
- offerte: niente scarto "senza valore" della campana (scartava 330-420 candidati a turno, quasi tutte le
  imprese). Il valore in avanti di un candidato si conta come se la comunità crescesse dai due lati (quota
  condivisa mai sotto QUOTA_MINIMA_*), e le aziende ricevono bonus alti tutto l'anno come in manche 1 (290 € alle
  industrie, 250 € alle altre aziende di un'altra CER, 100 € a quelle libere, che accettano il 90-100% delle
  volte già così). Le famiglie riempiono i posti rimasti con 20 € (pagati dalla quota d'ingresso);
- listino che tiene i membri invece di pagare tutti di più: premio minimo sul prelievo di giorno dal primo turno
  (non dall'apertura del mercato, arrivata al turno 4 nella finale); pareggio con segmenti senza sovrapposizioni
  (produttori e industrie con l'immissione, PMI consumatrici col prelievo) e tutti sempre attivi: il 70% del peso
  di ogni segmento deve valere 1,15 volte il miglior rivale per i nostri membri (sotto 1 escono il 20-33% a turno
  di industrie, produttori e PMI prosumer, misurato su tutte le registrazioni) e 1,5 volte per i candidati (gli
  ingressi spontanei crescono col rapporto). Il pareggio spende al più metà dell'incentivo atteso e si rifà
  entro la spesa che la cassa prevista regge; il rientro abbassa tutto nella stessa proporzione invece di
  tagliare per prima l'immissione delle ore sature (i produttori d'estate, che poi uscivano). Quello che il
  listino non spende va ai bonus: nel what-if è la combinazione che rende di più;
- permanenza un poco sopra quella del miglior rivale (mai oltre PERMANENZA_*_MAX).

Restano dalla finale: veto sotto 1,2 volte il listino d'origine (0 accettate su 44 sotto la soglia), quota di
sociale al 12%, rabbocco finale, rientro del listino nella cassa prevista, anti-coincidenza con le note.
Nessun testo libero viene letto qui. Ogni politica, se fallisce, ricade su quella della finale.
"""
from __future__ import annotations

import dataclasses
import logging
from dataclasses import dataclass

from cer import config
from cer.cassa import fido
from cer.cassa.comune import cassa_eur, fido_eur
from cer.comuni import FASCE, come_dict, data, limite, numero
from cer.listino import base as listino_base
from cer.listino import pareggio
from cer.mercato import (GESTIONE_PER_MEMBRO, GIORNI_MESE, candidati_puliti, cer_di_origine, costo_listino,
                         energia_candidato, listini_concorrenti, profili_tipo, solare_per_stimare_candidati,
                         valore_listino)
from cer.offerte import furto
from cer.osservazione.analisi import FASCE_DI_GIORNO, Analisi
from cer.strategia import finale

log = logging.getLogger("aggressiva")

PIANO = "presa"                    # budget pieno, pareggio e bonus sul margine larghi (finale.PIANI)

# ---- listino ----
# Il pareggio spende al più metà dell'incentivo atteso, niente cassa: quello che resta nella cassa prevista va ai
# bonus. Nel what-if su nove partite 0,5 batte 0,65 e 0,85 (con 0,25 della cassa) in incentivo e in cassa minima.
QUOTA_PAREGGIO = 0.5
QUOTA_CASSA_PAREGGIO = 0.0
# Segmenti in ordine di priorità, senza sovrapposizioni: le industrie si tengono con l'immissione (dai rivali
# prendono soprattutto quella), le PMI consumatrici col prelievo di giorno. Nella finale le industrie stavano
# anche fra i consumatori e il prelievo alzato per loro (fino a 0,12 €/kWh) finiva il budget prima dei produttori.
SEGMENTI = (
    pareggio.Segmento("produttori_imprese", "impresa", "immissione", (1, 2, 3, 4),
                      ("produttore_immissione_totale", "pmi_prosumer", "piccola_industria"), 0.6),
    pareggio.Segmento("consumatori_imprese", "impresa", "prelievo", (2, 3, 4), ("pmi_consumatrice",), 0.3),
    pareggio.Segmento("produttori_famiglie", "non_impresa", "immissione", (1, 2, 3, 4), ("famiglia_prosumer",), 0.6),
    pareggio.Segmento("consumatori_famiglie", "non_impresa", "prelievo", (2, 3, 4), ("famiglia_consumatrice",), 0.45),
)
OBIETTIVI = pareggio.Obiettivi(
    theta_tenere=1.15,             # uscite dei nostri membri: 20-33% a turno sotto 1, 2-4% fra 1 e 1,2
    quota_obiettivo=0.7,           # provato 0,9: più spesa, meno incentivo nel what-if
    segmenti=SEGMENTI,
    sempre_attivi=tuple(segmento.nome for segmento in SEGMENTI),
    tetto_minimo=0.6,              # un kWh non vale mai meno del 60% della tariffa per il pareggio (i produttori
    #                                d'estate valgono poco adesso, ma senza di loro l'autunno resta senza immissione)
    con_candidati=True,            # anche i candidati: gli ingressi spontanei crescono col rapporto col rivale
    theta_prendere=1.5,            # (aziende in un'altra CER: 3-7% a turno fra 1,2 e 2,5, 8-26% sopra 2,5)
    theta_libero=1.5,
)
GIRI_RIENTRO = 4
TOGLI_ECCESSO = False             # provato: togliere l'eccesso alle PMI consumatrici frena gli ingressi spontanei
RIENTRO_CON_RISERVA = True
GIRI_PAREGGIO = 3
SCALA_MINIMA = 0.5                 # il rientro proporzionale non scende sotto metà del listino in un turno

# ---- permanenza ----
PERMANENZA_SOPRA_RIVALE = 0.1      # €/mese sopra il miglior rivale
PERMANENZA_PRIVATI_MIN, PERMANENZA_PRIVATI_MAX = 1.0, 2.0
PERMANENZA_IMPRESE_MIN, PERMANENZA_IMPRESE_MAX = 0.5, 1.5

# ---- offerte ----
QUOTA_MINIMA_IMMISSIONE = 0.35     # quota condivisa in avanti di un kWh immesso (la comunità cresce dai due lati)
QUOTA_MINIMA_PRELIEVO_GIORNO = 0.30
TURNI_IN_AVANTI_MAX = 16           # turni di margine contati per un nuovo membro
MARGINE_MINIMO_EUR = 25.0
BONUS_LIBERI_EUR = 100.0           # aziende senza CER: 93-100% di accettazione già fino a 100 €
BONUS_SU_MARGINE_MAX = 0.8
PRUDENZA_COSTO = 0.2               # costo atteso di un bonus: bonus × min(1, p + 0,2)
COSTO_GRATIS_EUR = 0.01
RAPPORTO_SENZA_CONFRONTO = 10.0
INDUSTRIA = "piccola_industria"
EURO_TRASCURABILI = 1e-6


# ------------------------------------------------------------------ parametri e marginali

def _miglior_permanenza_rivale(obs) -> dict:
    """{categoria: €/mese} più alta fra le altre CER (0 se non se ne conosce nessuna)."""
    nostro_id = come_dict(obs.get("cer")).get("id")
    migliore = {"non_impresa": 0.0, "impresa": 0.0}
    for _, _, permanenza in listini_concorrenti(obs, nostro_id):
        for categoria in migliore:
            migliore[categoria] = max(migliore[categoria], permanenza.get(categoria, 0.0))
    return migliore


def parametri(par: dict, obs, ctx) -> dict:
    """Piano "presa" sempre (lo stratega non può ridurre le offerte) e permanenza appena sopra il miglior rivale."""
    try:
        rivale = _miglior_permanenza_rivale(obs)
        privati = min(PERMANENZA_PRIVATI_MAX, max(PERMANENZA_PRIVATI_MIN,
                                                  rivale["non_impresa"] + PERMANENZA_SOPRA_RIVALE))
        imprese = min(PERMANENZA_IMPRESE_MAX, max(PERMANENZA_IMPRESE_MIN, rivale["impresa"] + PERMANENZA_SOPRA_RIVALE))
        return {**par, "piano": PIANO, "permanenza_eur_mese": round(privati, 2),
                "permanenza_imprese_eur_mese": round(imprese, 2)}
    except Exception:  # noqa: BLE001
        log.exception("aggressiva: parametri falliti, quelli della finale")
        return {**par, "piano": PIANO}


def marginali(analisi: Analisi, obs, ctx) -> Analisi:
    """Marginali della finale (media su tre turni) con il prelievo di giorno almeno MPRE_MIN_GIORNO dal primo
    turno, senza aspettare che il mercato si apra."""
    analisi = finale.marginali(analisi, obs, ctx)
    try:
        cfg = config.da_contesto(ctx)
        prelievo = [max(quota, cfg.MPRE_MIN_GIORNO) if fascia in FASCE_DI_GIORNO else quota
                    for fascia, quota in enumerate(analisi.marginale_prelievo)]
        return dataclasses.replace(analisi, marginale_prelievo=prelievo)
    except Exception:  # noqa: BLE001
        log.exception("aggressiva: marginali falliti, quelli della finale")
        return analisi


# ------------------------------------------------------------------ listino

def _clienti_membri(segmento, analisi: Analisi, obs, membri) -> list:
    nostro_id = come_dict(obs.get("cer")).get("id")
    concorrenti = listini_concorrenti(obs, nostro_id)
    return pareggio._clienti_del_segmento(segmento, analisi, obs, membri, concorrenti, nostro_id,
                                          analisi.giorni / GIORNI_MESE, OBIETTIVI)


def togli_eccesso(listino, analisi: Analisi, obs, membri, par, info) -> None:
    """Abbassa ogni segmento al livello più basso che tiene ancora il 90% dei suoi membri a 1,15 volte il miglior
    rivale: i soldi che si pagano oltre (in manche 1 le PMI consumatrici prendevano 2-4 volte il rivale) vanno ai
    segmenti che rischiano di uscire."""
    permanenza = finale._permanenza_per_categoria(par)
    mesi = analisi.giorni / GIORNI_MESE
    tagli = {}
    for segmento in SEGMENTI:
        clienti = _clienti_membri(segmento, analisi, obs, membri)
        if not clienti:
            continue
        categoria, canale = segmento.categoria, segmento.canale
        prezzi = listino[categoria][canale]
        massimo = max(prezzi[fascia] for fascia in segmento.fasce)
        if massimo <= EURO_TRASCURABILI:
            continue

        def con_livello(livello: float) -> dict:
            nuovo = {c: {k: list(v) for k, v in listino[c].items()} for c in listino}
            for fascia in segmento.fasce:
                nuovo[categoria][canale][fascia] = round(min(prezzi[fascia], livello), 4)
            return nuovo

        def tiene(livello: float) -> bool:
            return pareggio._quota_alla_pari(con_livello(livello), categoria, clienti, permanenza[categoria],
                                             mesi) >= OBIETTIVI.quota_obiettivo

        if not tiene(massimo):
            continue
        livello = pareggio._livello_piu_basso(tiene, massimo)
        if livello is not None and livello < massimo - EURO_TRASCURABILI:
            nuovo = con_livello(livello)
            listino[categoria][canale] = nuovo[categoria][canale]
            tagli[segmento.nome] = round(livello, 4)
    if tagli:
        info["eccesso_tolto"] = tagli


def rientro_proporzionale(listino, analisi: Analisi, obs, membri, ctx, info) -> None:
    """Il listino resta dentro la cassa prevista (gli stessi conti della finale) ma si abbassa tutto nella stessa
    proporzione: il rientro della finale tagliava prima l'immissione nelle ore sature, cioè i produttori d'estate,
    che poi uscivano (rapporto col miglior rivale 0,02-0,4 nel replay della manche 1)."""
    try:
        scale = []
        for _ in range(GIRI_RIENTRO):
            costo = costo_listino(listino, membri)
            da_togliere = finale._da_togliere(listino, analisi, obs, membri, ctx, con_riserva=RIENTRO_CON_RISERVA)
            if costo <= EURO_TRASCURABILI or da_togliere <= EURO_TRASCURABILI:
                break
            fattore = max(SCALA_MINIMA, 1.0 - da_togliere / costo)
            for categoria in listino:
                for canale in listino[categoria]:
                    listino[categoria][canale] = [round(prezzo * fattore, 4) for prezzo in listino[categoria][canale]]
            scale.append(round(fattore, 3))
            if fattore <= SCALA_MINIMA:
                break
        if scale:
            info["rientro"] = scale
    except Exception:  # noqa: BLE001
        log.exception("aggressiva: rientro proporzionale fallito, quello della finale")
        finale.rientro(listino, analisi, obs, membri, ctx, info)


def _copia(listino) -> dict:
    return {categoria: {canale: list(prezzi) for canale, prezzi in listino[categoria].items()} for categoria in listino}


def _pareggio_nella_cassa(listino, analisi: Analisi, obs, membri, par, info, ctx, sopra_il_pavimento: float) -> None:
    """Pareggio entro la spesa che la cassa prevista regge: si pareggia, si guarda quanto il rientro taglierebbe e,
    se taglia, si rifà il pareggio dal listino di prima con la spesa che resta. Così i soldi vanno ai segmenti in
    ordine di priorità invece di essere tolti a tutti nella stessa proporzione."""
    prima = _copia(listino)
    entrata_attesa = numero(info.get("entrata_attesa"))
    spesa_ammessa = max(costo_listino(listino, membri),
                        QUOTA_PAREGGIO * entrata_attesa + QUOTA_CASSA_PAREGGIO * sopra_il_pavimento)
    permanenza = finale._permanenza_per_categoria(par)
    for _ in range(GIRI_PAREGGIO):
        prova = _copia(prima)
        pareggio.pareggia(prova, analisi, obs, membri, permanenza, spesa_ammessa, info, spesa_imprese_max=None,
                          obiettivi=OBIETTIVI)
        costo = costo_listino(prova, membri)
        da_togliere = finale._da_togliere(prova, analisi, obs, membri, ctx, con_riserva=RIENTRO_CON_RISERVA)
        for categoria in listino:
            listino[categoria] = prova[categoria]
        if da_togliere <= EURO_TRASCURABILI or costo <= EURO_TRASCURABILI:
            return
        nuova_spesa = max(costo_listino(prima, membri), costo - da_togliere)
        if nuova_spesa >= spesa_ammessa - EURO_TRASCURABILI:
            return
        spesa_ammessa = nuova_spesa
        info["pareggio_spesa"] = round(spesa_ammessa, 2)


def tetti_aggressiva(listino, analisi: Analisi, obs, membri, par, perm_costo, info, ctx) -> None:
    """Tetti della finale sulla cassa sopra il pavimento; poi si toglie l'eccesso ai segmenti già ben tenuti, si
    alzano quelli a rischio (θ 1,15 sui nostri membri, 90% del peso, tutti i segmenti, entro la spesa ammessa) e
    infine il rientro proporzionale nella cassa prevista."""
    try:
        cfg = config.da_contesto(ctx)
        oggi = data(obs.get("tick_start"))
        frenato = fido.freno(obs, ctx)
        fido_lim = -fido_eur(obs, ctx)
        sopra_il_pavimento = 0.0 if frenato else max(0.0, cassa_eur(obs) - max(fido_lim, fido.pavimento(ctx, oggi)))
        quota_premi = finale.QUOTA_PREMI_COL_FRENO if frenato else cfg.QUOTA_PREMI_MAX
        listino_base.applica_tetti(listino, analisi, obs, membri, par, perm_costo, info, ctx,
                                   disponibile_eur=sopra_il_pavimento, quota_max=quota_premi, imprese_sull_anno=True)
        if TOGLI_ECCESSO:
            togli_eccesso(listino, analisi, obs, membri, par, info)
        if not frenato:
            _pareggio_nella_cassa(listino, analisi, obs, membri, par, info, ctx, sopra_il_pavimento)
        rientro_proporzionale(listino, analisi, obs, membri, ctx, info)
        stato_del_turno = finale.stato(ctx)
        stato_del_turno["freno"] = frenato
        costo = costo_listino(listino, membri)
        stato_del_turno["premi_giorno"] = costo / max(analisi.giorni, 1.0)
        stato_del_turno["quota_imm"] = (sum(listino[m["categoria"]]["immissione"][f] * m["immissione"][f]
                                            for m in membri for f in range(FASCE)) / costo
                                        if costo > EURO_TRASCURABILI else None)
        info["freno"] = frenato
    except Exception:  # noqa: BLE001
        log.exception("aggressiva: tetti falliti, quelli della finale")
        finale.tetti_finale(listino, analisi, obs, membri, par, perm_costo, info, ctx)


# ------------------------------------------------------------------ offerte

@dataclass
class _Proposta:
    id: str
    tipo: str
    bonus: float
    p: float
    kwh_avanti: float      # kWh condivisi attesi fino a fine partita se accetta
    costo: float           # € attesi
    gratis: bool
    rapporto: float | None


def _bonus(tipo: str, libero: bool, margine: float, frenato: bool, bonus_max: float, cfg) -> float:
    """Famiglie 20 €; industrie 290 €; altre aziende 250 € (100 € se libere); mai oltre l'80% del margine in
    avanti (ma almeno la quota d'ingresso); col freno solo la quota d'ingresso."""
    if tipo.startswith("famiglia"):
        bonus = cfg.BONUS_FAMIGLIA_EUR
    elif libero:
        bonus = BONUS_LIBERI_EUR
    elif tipo == INDUSTRIA:
        bonus = cfg.BONUS_INDUSTRIA_EUR
    else:
        bonus = cfg.BONUS_AZIENDA_EUR
    if not tipo.startswith("famiglia"):
        bonus = min(bonus, max(cfg.QUOTA_INGRESSO_EUR, BONUS_SU_MARGINE_MAX * margine))
    if frenato:
        bonus = min(bonus, cfg.QUOTA_INGRESSO_EUR)
    return round(min(bonus, bonus_max), 2)


def _valuta(candidato, analisi: Analisi, obs, listino, par, contesto_offerte: dict) -> _Proposta | None:
    cfg = contesto_offerte["cfg"]
    tipo, categoria = candidato["tipo"], candidato["categoria"]
    immissione, prelievo = energia_candidato(candidato, analisi, contesto_offerte["solare"], contesto_offerte["forme"])
    quota_imm = [max(analisi.marginale_immissione[f], QUOTA_MINIMA_IMMISSIONE) for f in range(FASCE)]
    quota_pre = [max(analisi.marginale_prelievo[f], QUOTA_MINIMA_PRELIEVO_GIORNO if f in FASCE_DI_GIORNO else 0.0)
                 for f in range(FASCE)]
    condivisa = sum(immissione[f] * quota_imm[f] + prelievo[f] * quota_pre[f] for f in range(FASCE))
    turni = contesto_offerte["turni"]
    premio = valore_listino(listino, categoria, immissione, prelievo)
    valore_nostro = premio + contesto_offerte["permanenza"][categoria] * contesto_offerte["mesi"]
    margine = contesto_offerte["valore_kwh"] * condivisa * turni - (premio + GESTIONE_PER_MEMBRO) * turni
    if margine <= (0.0 if tipo.startswith("famiglia") else MARGINE_MINIMO_EUR) or condivisa * turni < 1:
        contesto_offerte["scartati"]["senza_valore"] += 1
        return None
    origine = cer_di_origine(candidato, contesto_offerte["nostro_id"])
    concorrenti = contesto_offerte["concorrenti"]

    def vale_da(listino_rivale, permanenza_rivale) -> float:
        return valore_listino(listino_rivale, categoria, immissione, prelievo) + permanenza_rivale[categoria] * \
            contesto_offerte["mesi"]

    migliore = max((vale_da(*concorrenti[c]) for c in concorrenti), default=0.0)
    if origine is not None:
        da_lei = vale_da(*concorrenti[origine]) if origine in concorrenti else migliore
        rapporto = valore_nostro / da_lei if da_lei > EURO_TRASCURABILI else RAPPORTO_SENZA_CONFRONTO
        rapporto_migliore = None
        if rapporto < cfg.SOGLIA_VETO:
            contesto_offerte["scartati"]["veto"] += 1
            return None
    else:
        rapporto = RAPPORTO_SENZA_CONFRONTO
        rapporto_migliore = valore_nostro / migliore if migliore > EURO_TRASCURABILI else None
    bonus = _bonus(tipo, origine is None, margine, contesto_offerte["frenato"], contesto_offerte["bonus_max"], cfg)
    if bonus <= 0:
        return None
    fiducia = contesto_offerte["fiducie"].get(origine) if origine else None
    p = furto.accettazione(tipo, origine is None, bonus, rapporto, cfg.SOGLIA_VETO, fiducia, False, rapporto_migliore)
    if p <= 0:
        contesto_offerte["scartati"]["veto"] += 1
        return None
    gratis = bonus <= cfg.QUOTA_INGRESSO_EUR
    costo = COSTO_GRATIS_EUR if gratis else bonus * min(1.0, p + PRUDENZA_COSTO)
    return _Proposta(candidato["id"], tipo, bonus, p, condivisa * turni, costo, gratis,
                     round(rapporto, 3) if origine else None)


def offerte_aggressiva(analisi: Analisi, obs, membri, listino, par, budget, info_listino, ctx):
    """Tutti i posti delle offerte: prima le aziende per kWh in avanti attesi per euro (entro il budget atteso e
    lo scenario peggiore), poi le famiglie a 20 € nei posti rimasti. Se qualcosa va storto, le offerte della
    finale."""
    try:
        return _offerte(analisi, obs, membri, listino, par, budget, ctx)
    except Exception:  # noqa: BLE001
        log.exception("aggressiva: offerte fallite, quelle della finale")
        return finale.offerte_finale(analisi, obs, membri, listino, par, budget, info_listino, ctx)


def _offerte(analisi: Analisi, obs, membri, listino, par, budget, ctx):
    cfg = config.da_contesto(ctx)
    budget_peggiore = numero(finale.stato(ctx).get("budget_peggiore"))
    max_offerte = int(numero(limite(obs, "max_offerte", 0)))
    nostro_id = come_dict(obs.get("cer")).get("id")
    inizio = data(obs.get("tick_start"))
    contesto_offerte = {
        "cfg": cfg, "solare": solare_per_stimare_candidati(obs, analisi), "forme": profili_tipo(analisi, membri),
        "turni": max(0, min(analisi.turni_rimasti - 1, TURNI_IN_AVANTI_MAX)),
        "permanenza": finale._permanenza_per_categoria(par), "mesi": analisi.giorni / GIORNI_MESE,
        "valore_kwh": analisi.tariffa * (1 + par["peso_incentivo"]), "nostro_id": nostro_id,
        "concorrenti": {i: (l, p) for i, l, p in listini_concorrenti(obs, nostro_id)},
        "fiducie": {come_dict(c).get("id"): numero(come_dict(c).get("fiducia"), 0, 1, 0.5)
                    for c in (come_dict(obs.get("market")).get("cers") or []) if isinstance(c, dict)},
        "frenato": bool(finale.stato(ctx).get("freno")), "bonus_max": numero(limite(obs, "bonus_max_eur", 0.0)),
        "scartati": {"bloccati": 0, "veto": 0, "senza_valore": 0},
    }
    gia_membri = {membro["id"] for membro in analisi.membri}
    proposte = []
    for candidato in candidati_puliti(obs):
        if candidato["id"] in gia_membri:
            continue
        libero_dal = data(candidato["libero_dal"])
        if libero_dal and inizio and libero_dal > inizio:
            contesto_offerte["scartati"]["bloccati"] += 1
            continue
        proposta = _valuta(candidato, analisi, obs, listino, par, contesto_offerte)
        if proposta is not None:
            proposte.append(proposta)

    pagate = sorted((p for p in proposte if not p.gratis), key=lambda p: -p.p * p.kwh_avanti / max(p.costo, 1.0))
    gratis = sorted((p for p in proposte if p.gratis), key=lambda p: -p.p * p.kwh_avanti)
    scelte, speso, nominale = [], 0.0, 0.0
    for proposta in pagate:
        if len(scelte) >= max_offerte:
            break
        if speso + proposta.costo > budget or nominale + proposta.bonus > budget_peggiore:
            continue
        scelte.append(proposta)
        speso += proposta.costo
        nominale += proposta.bonus
    for proposta in gratis:
        if len(scelte) >= max_offerte:
            break
        scelte.append(proposta)
    offerte = [{"candidate_id": p.id, "bonus_eur": p.bonus} for p in scelte]
    attese = sum(p.p for p in scelte)
    memoria = finale._memoria(ctx)
    if isinstance(ctx, dict) and isinstance(ctx.get("stato"), dict):
        memoria.setdefault("offerte_attese", {})[int(numero(obs.get("tick")))] = {"n": len(scelte),
                                                                                  "attese": round(attese, 1)}
    return offerte, {
        "metodo": "aggressiva", "attese": round(attese, 1), "valutati": len(proposte),
        "scartati": contesto_offerte["scartati"], "budget_atteso": round(budget, 2),
        "budget_peggiore": round(budget_peggiore, 2), "bonus_nominali": round(nominale, 2),
        "kwh_avanti_attesi": round(sum(p.p * p.kwh_avanti for p in scelte)),
        "scelti": [{"id": p.id, "bonus": p.bonus, "tipo": p.tipo, "p": round(p.p, 2), "gratis": p.gratis,
                    "kwh": round(p.kwh_avanti), "rapporto": p.rapporto} for p in scelte]}
