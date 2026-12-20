"""Offerte di base (manche 1): filtro deterministico dei candidati, stima dell'energia condivisa che porterebbero,
bonus come quota del margine atteso, scelta a zaino (ottimizza.py) entro il budget del turno."""
from __future__ import annotations

from datetime import date

from cer.cassa.disponibile import disponibile
from cer.comuni import FASCE, come_dict, data, limite, numero
from cer.mercato import (GESTIONE_PER_MEMBRO, ORIZZONTE_MAX, candidati_puliti, costo_listino, e_produttore,
                         energia_candidato, listini_concorrenti, profili_tipo, solare_per_stimare_candidati,
                         valore_listino)
from cer.offerte import ottimizza
from cer.osservazione.analisi import Analisi

QUOTA_INGRESSO = 20.0           # trattata come costo, per prudenza (nella prova risultava entrata)
P_ACCETTA_LIBERO = 0.35
P_ACCETTA_ALTRA_CER = 0.08
P_ACCETTA_MAX = 0.9
VANTAGGIO_SULLA_SUA_CER = 1.2   # se il nostro premio supera di tanto quello della sua CER...
SPINTA_SE_PIU_CONVENIENTI = 1.5  # ...la probabilità che accetti cresce di tanto
BONUS_DI_RIFERIMENTO_EUR = 300  # ogni 300 € di bonus la probabilità di accettare raddoppia (fino al massimo)
QUOTA_BONUS = 0.3               # bonus = quota del margine atteso
BONUS_MINIMO_EUR = 20.0
MARGINE_MINIMO_EUR = 25         # sotto questo margine sull'orizzonte il candidato non vale un'offerta
CONDIVISA_MINIMA_KWH = 1
QUOTA_BUDGET_OFFERTE = 0.35
QUOTA_BUDGET_BASE, QUOTA_BUDGET_PER_AGGRESSIVITA = 0.6, 0.8


def condivisa_in_piu(immissione: list[float], prelievo: list[float], marginale_immissione: list[float],
                     spazio_immissione: list[float], marginale_prelievo: list[float],
                     spazio_prelievo: list[float]) -> tuple[list[float], list[float]]:
    """kWh condivisi in più per fascia se entra chi immette e preleva i kWh dati, sui due canali: la parte
    marginale di ogni kWh, mai oltre lo spazio libero nella fascia."""
    da_immissione = [min(immissione[fascia] * marginale_immissione[fascia], spazio_immissione[fascia])
                     for fascia in range(FASCE)]
    da_prelievo = [min(prelievo[fascia] * marginale_prelievo[fascia], spazio_prelievo[fascia])
                   for fascia in range(FASCE)]
    return da_immissione, da_prelievo


def _probabilita_di_accettare(candidato: dict, premio: float, bonus: float, listino_della_sua_cer: dict | None,
                              immissione: list[float], prelievo: list[float]) -> float:
    """Stima della manche 1: una base diversa per chi è libero e per chi sta in un'altra CER, più alta se il
    nostro listino gli rende nettamente più di quello della sua CER, e crescente col bonus."""
    p_accetta = P_ACCETTA_ALTRA_CER if candidato["cer_attuale"] else P_ACCETTA_LIBERO
    if listino_della_sua_cer is not None:
        premio_dalla_sua_cer = valore_listino(listino_della_sua_cer, candidato["categoria"], immissione, prelievo)
        if premio > VANTAGGIO_SULLA_SUA_CER * premio_dalla_sua_cer:
            p_accetta *= SPINTA_SE_PIU_CONVENIENTI
    return min(p_accetta * (1 + bonus / BONUS_DI_RIFERIMENTO_EUR), P_ACCETTA_MAX)


def scegli(analisi: Analisi, obs, membri, listino, par, budget_eur, fase2: bool,
           ctx: dict | None = None) -> tuple[list[dict], dict]:
    """(offerte, info): le offerte del turno [{"candidate_id", "bonus_eur"}] e il riepilogo per il diario.
    fase2: fase "consumatori" del listino, in cui un consumatore pesa quanto un produttore."""
    inizio_turno = data(obs.get("tick_start")) or date.min
    solare = solare_per_stimare_candidati(obs, analisi)
    forme_consumo = profili_tipo(analisi, membri)
    nostro_id = come_dict(obs.get("cer")).get("id")
    listini_per_cer = {id_cer: listino_cer for id_cer, listino_cer, _ in listini_concorrenti(obs, nostro_id)}
    peso_consumatori = 1.0 if fase2 else par["peso_consumatori"]
    turni_contati = max(min(analisi.turni_rimasti - 1, ORIZZONTE_MAX), 0)
    bonus_max = numero(limite(obs, "bonus_max_eur", 0.0))
    max_offerte = int(numero(limite(obs, "max_offerte", 0)))
    gia_membri = {membro["id"] for membro in analisi.membri}

    voci, dettagli, uso = [], {}, {}
    scartati = {"bloccati": 0, "altre_cer": 0, "senza_valore": 0}
    for candidato in candidati_puliti(obs):
        id_candidato = candidato["id"]
        if id_candidato in gia_membri:
            continue
        libero_dal = data(candidato["libero_dal"])
        if libero_dal and libero_dal > inizio_turno:          # permanenza minima ancora attiva altrove
            scartati["bloccati"] += 1
            continue
        if candidato["cer_attuale"] and not par["altre_cer"]:
            scartati["altre_cer"] += 1
            continue
        immissione, prelievo = energia_candidato(candidato, analisi, solare, forme_consumo)
        condivisa_immissione, condivisa_prelievo = condivisa_in_piu(
            immissione, prelievo, analisi.marginale_immissione, analisi.spazio_immissione,
            analisi.marginale_prelievo, analisi.spazio_prelievo)
        condivisa = sum(condivisa_immissione) + sum(condivisa_prelievo)
        premio = valore_listino(listino, candidato["categoria"], immissione, prelievo)
        margine = analisi.tariffa * condivisa - premio - GESTIONE_PER_MEMBRO
        if margine * turni_contati < MARGINE_MINIMO_EUR or condivisa < CONDIVISA_MINIMA_KWH:
            scartati["senza_valore"] += 1
            continue
        bonus = round(min(bonus_max, max(BONUS_MINIMO_EUR, QUOTA_BONUS * margine * turni_contati)), 2)
        if bonus > bonus_max or bonus <= 0:
            continue
        p_accetta = _probabilita_di_accettare(candidato, premio, bonus, listini_per_cer.get(candidato["cer_attuale"]),
                                              immissione, prelievo)
        peso = 1.0 if e_produttore(candidato) else peso_consumatori
        kwh_condivisi_attesi = p_accetta * condivisa * turni_contati * peso
        voci.append((id_candidato, kwh_condivisi_attesi, bonus + QUOTA_INGRESSO))
        uso[id_candidato] = [p_accetta * kwh for kwh in condivisa_immissione + condivisa_prelievo]
        dettagli[id_candidato] = {"bonus": bonus, "tipo": candidato["tipo"], "kwh": round(condivisa),
                                  "p": round(p_accetta, 2)}

    spazio_libero = analisi.spazio_immissione + analisi.spazio_prelievo
    scelti, metodo = ottimizza.zaino(voci, budget_eur, max_offerte, uso, spazio_libero)
    offerte = [{"candidate_id": id_candidato, "bonus_eur": dettagli[id_candidato]["bonus"]} for id_candidato in scelti]
    return offerte, {"metodo": metodo, "valutati": len(voci), "scartati": scartati,
                     "scelti": [dict(id=id_candidato, **dettagli[id_candidato]) for id_candidato in scelti]}


def budget(obs, analisi: Analisi, par, membri, listino, sociale_eur, perm_costo, ctx: dict | None = None) -> float:
    """Budget per bonus (e campagne) del turno: una quota del disponibile dopo sociale, permanenza e listino.
    (Con USA_CRISI la strategia usa invece cassa.budget_offerte, il budget a impegni.)"""
    rimasto = max(0.0, disponibile(obs) - sociale_eur - perm_costo - costo_listino(listino, membri))
    spinta = QUOTA_BUDGET_BASE + QUOTA_BUDGET_PER_AGGRESSIVITA * par["aggressivita"]
    return min(rimasto * QUOTA_BUDGET_OFFERTE * spinta, rimasto)
