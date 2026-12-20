"""Pareggio mirato del listino (piano-manche-finale.md, sezione 6, correzione 2, prima versione senza solver).

Per i segmenti che rendono si confronta il valore del nostro listino con quello del miglior concorrente sullo
stesso profilo (kWh per fascia del membro o del candidato): uscite 3 su 3.159 quando valevamo almeno quanto il
miglior concorrente, 136 su 2.747 quando valevamo meno. Si alza solo il canale che conta per il segmento:
- consumatori di giorno (PMI consumatrici, industrie; famiglie consumatrici quando il prelievo diurno è già
  condiviso): prelievo nelle fasce 8-20;
- produttori quando la loro immissione di giorno è condivisa (inverno): immissione nelle fasce 8-16.
Il livello è il più basso che porta almeno QUOTA_OBIETTIVO del peso del segmento a θ volte il miglior concorrente
(θ = THETA_TENERE per i nostri membri, THETA_PRENDERE per i bersagli delle offerte), mai sopra il tetto di fascia
(tariffa × quota condivisa in avanti) né oltre la spesa ammessa. Ogni errore lascia il listino com'era.
Nessun testo libero viene letto qui.
"""
from __future__ import annotations

import logging

from cer.comuni import FASCE, come_dict, limite, numero
from cer.mercato import (FRAZIONE_IMMESSA, PR_FOTOVOLTAICO, PROFILO_CONSUMO, candidati_puliti, costo_listino,
                         listini_concorrenti, profili_tipo, solare_fasce, valore_listino)
from cer.osservazione.analisi import PRODUTTORI

log = logging.getLogger("pareggio")

THETA_TENERE = 1.05
THETA_PRENDERE = 1.2
QUOTA_OBIETTIVO = 0.8
SCONTO_DICHIARAZIONI = 0.8
PASSI = 18

# (nome, categoria, canale, fasce alzate, tipi, soglia di attivazione sulla quota condivisa di 8-16)
SEGMENTI = (
    ("consumatori_imprese", "impresa", "prelievo", (2, 3, 4), ("pmi_consumatrice", "piccola_industria"), 0.3),
    ("produttori_imprese", "impresa", "immissione", (2, 3), ("produttore_immissione_totale", "pmi_prosumer",
                                                             "piccola_industria"), 0.6),
    # famiglie consumatrici solo quando il prelievo di giorno è già condiviso da solo (primavera ed estate)
    ("consumatori_famiglie", "non_impresa", "prelievo", (2, 3, 4), ("famiglia_consumatrice",), 0.45),
    ("produttori_famiglie", "non_impresa", "immissione", (2, 3), ("famiglia_prosumer",), 0.6),
)


def _kwh_candidato(c: dict, a, solare: list[float], profili: dict) -> tuple[list[float], list[float]]:
    tipo = c["tipo"]
    produttore = tipo in PRODUTTORI and c["kwp"] > 0
    imm = [0.0] * FASCE
    if produttore:
        kwp = c["kwp"] * SCONTO_DICHIARAZIONI
        imm = [kwp * solare[f] * PR_FOTOVOLTAICO * FRAZIONE_IMMESSA.get(tipo, 0.6) for f in range(FASCE)]
    consumo = c["consumo_kwh"] * SCONTO_DICHIARAZIONI * a.giorni / 365
    forma = profili.get(tipo, PROFILO_CONSUMO)
    pre = [consumo * forma[f] * (0.6 if produttore else 1.0) for f in range(FASCE)]
    return imm, pre


def _attivo(canale: str, a, soglia: float) -> bool:
    """Il segmento rende solo dove l'energia in più sarebbe condivisa (fasce 8-16)."""
    marg = a.marginale_immissione if canale == "immissione" else a.marginale_prelievo
    return (marg[2] + marg[3]) / 2 >= soglia


def profili_segmento(a, obs, membri, tipi, cat, nostro_id) -> list[dict]:
    """[{"immissione", "prelievo", "theta", "peso", "rivali"}]: i nostri membri (si tengono) e i candidati contattabili
    (si prendono). rivali = None per confrontare con tutti i concorrenti, oppure l'id della CER d'origine."""
    out = []
    for m in membri:
        if m["tipo"] in tipi and m["categoria"] == cat:
            peso = sum(m["prelievo"]) + sum(m["immissione"])
            if peso > 0.5:
                out.append({"immissione": m["immissione"], "prelievo": m["prelievo"], "theta": THETA_TENERE, "peso": peso,
                            "rivali": None})
    solare = solare_fasce(obs)
    if sum(solare) <= 0:
        solare = [x * a.giorni for x in a.kwh_per_kwp_giorno]
    profili = profili_tipo(a, membri)
    gia = {m["id"] for m in membri}
    for c in candidati_puliti(obs):
        if c["id"] in gia or c["tipo"] not in tipi or c["categoria"] != cat:
            continue
        imm, pre = _kwh_candidato(c, a, solare, profili)
        peso = sum(imm) + sum(pre)
        if peso <= 0.5:
            continue
        origine = c["cer_attuale"] if c["cer_attuale"] and c["cer_attuale"] != nostro_id else None
        out.append({"immissione": imm, "prelievo": pre, "theta": THETA_PRENDERE if origine else 1.0, "peso": peso,
                    "rivali": origine})
    return out


def _quota_ok(lst, cat, prof, conc, perm_noi, mesi) -> float:
    tot = ok = 0.0
    for p in prof:
        v_noi = valore_listino(lst, cat, p["immissione"], p["prelievo"]) + perm_noi * mesi
        rivali = [(l, pc) for i, l, pc in conc if p["rivali"] is None or i == p["rivali"]]
        v_best = max((valore_listino(l, cat, p["immissione"], p["prelievo"]) + pc[cat] * mesi for l, pc in rivali), default=0.0)
        tot += p["peso"]
        if v_noi >= p["theta"] * v_best - 1e-9:
            ok += p["peso"]
    return ok / tot if tot > 0 else 1.0


def _con_livello(listino, cat, canale, fasce, livello, tetti) -> dict:
    nuovo = {c: {k: list(v) for k, v in listino[c].items()} for c in listino}
    for f in fasce:
        nuovo[cat][canale][f] = round(max(nuovo[cat][canale][f], min(tetti[f], livello)), 4)
    return nuovo


def pareggia(listino: dict, a, obs: dict, membri: list, perm: dict, spesa_max: float, info: dict) -> None:
    """Modifica il listino sul posto. spesa_max: costo del listino ammesso per il turno (sui membri attuali)."""
    try:
        hi = numero(limite(obs, "listino_max_eur_kwh", 0.3))
        nostro_id = come_dict(obs.get("cer")).get("id")
        conc = listini_concorrenti(obs, nostro_id)
        if not conc:
            return
        mesi = a.giorni / 30.4
        esito = {}
        for nome, cat, canale, fasce, tipi, soglia in SEGMENTI:
            if not _attivo(canale, a, soglia):
                continue
            prof = profili_segmento(a, obs, membri, tipi, cat, nostro_id)
            if not prof:
                continue
            marg = a.marginale_immissione if canale == "immissione" else a.marginale_prelievo
            tetti = [min(hi, a.tariffa * marg[f]) for f in range(FASCE)]
            prima = _quota_ok(listino, cat, prof, conc, perm.get(cat, 0.0), mesi)
            if prima >= QUOTA_OBIETTIVO:
                esito[nome] = {"prima": round(prima, 2)}
                continue
            alto = max(tetti[f] for f in fasce)
            if alto <= max(listino[cat][canale][f] for f in fasce) + 1e-6:
                esito[nome] = {"prima": round(prima, 2), "tetto": True}
                continue
            # il livello più basso che raggiunge l'obiettivo, entro la spesa
            lo, scelto = 0.0, None
            hi_l = alto
            for _ in range(PASSI):
                mid = (lo + hi_l) / 2
                prova = _con_livello(listino, cat, canale, fasce, mid, tetti)
                if (_quota_ok(prova, cat, prof, conc, perm.get(cat, 0.0), mesi) >= QUOTA_OBIETTIVO
                        and costo_listino(prova, membri) <= spesa_max):
                    scelto, hi_l = mid, mid
                else:
                    lo = mid
            if scelto is None:  # obiettivo fuori portata: il più alto che la spesa regge
                lo2, hi2, scelto = 0.0, alto, 0.0
                for _ in range(PASSI):
                    mid = (lo2 + hi2) / 2
                    if costo_listino(_con_livello(listino, cat, canale, fasce, mid, tetti), membri) <= spesa_max:
                        scelto, lo2 = mid, mid
                    else:
                        hi2 = mid
            nuovo = _con_livello(listino, cat, canale, fasce, scelto, tetti)
            for c in listino:
                listino[c] = nuovo[c]
            esito[nome] = {"prima": round(prima, 2), "livello": round(scelto, 4),
                           "dopo": round(_quota_ok(listino, cat, prof, conc, perm.get(cat, 0.0), mesi), 2)}
        if esito:
            info["pareggio"] = esito
    except Exception:  # noqa: BLE001
        log.exception("pareggio fallito: listino invariato")
