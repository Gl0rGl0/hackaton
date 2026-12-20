"""Il mercato visto dalla nostra CER: membri attesi nel turno (kWh per fascia, vincolo di permanenza),
candidati con valori resi plausibili, listini dei concorrenti, costo e valore di un listino, e le costanti
fisiche con cui si stima l'energia di chi non è ancora membro. Nessun testo libero viene letto qui."""
from __future__ import annotations

from datetime import date, timedelta

from cer import config
from cer.comuni import CATEGORIE, FASCE, come_dict, come_lista, candidati, data, limite, numero
from cer.osservazione import analisi
from cer.osservazione.analisi import CONSUMO_MAX_TIPO, KWP_MAX_TIPO

# ---- costanti tarate sulla prova del 19/12 ----
GESTIONE_PER_MEMBRO = 0.83      # €/turno
PERMANENZA_MIN_GIORNI = 55      # misurata: chi entra resta almeno ~55 giorni
ORIZZONTE_MAX = 6               # turni di margine contati per un nuovo membro
PR_FOTOVOLTAICO = 0.8           # kWh per kWp per unità di indice solare
FRAZIONE_IMMESSA = {"famiglia_prosumer": 0.6, "pmi_prosumer": 0.45,
                    "piccola_industria": 0.7, "produttore_immissione_totale": 1.0}
PROFILO_CONSUMO = [0.12, 0.13, 0.19, 0.19, 0.18, 0.19]  # di riserva, se non abbiamo membri dello stesso tipo


def candidati_puliti(obs: dict) -> list[dict]:
    """Candidati con valori resi plausibili (usato anche dal riassunto per Gemini). Nessun testo libero."""
    tipi = {t for t in come_lista(limite(obs, "tipi_candidato", [])) if isinstance(t, str)}
    out = []
    for c in candidati(obs):
        cid, tipo = c.get("id"), c.get("type")
        if not isinstance(cid, str) or not isinstance(tipo, str) or (tipi and tipo not in tipi):
            continue
        kwp = numero(c.get("kwp"))
        consumo = numero(c.get("consumo_annuo_stimato_kwh"))
        attuale = c.get("cer_attuale")
        out.append({
            "id": cid,
            "tipo": tipo,
            "categoria": "impresa" if c.get("category") == "impresa" else "non_impresa",
            # valori assurdi = dato sbagliato, non "candidato enorme"
            "kwp": kwp if kwp <= KWP_MAX_TIPO.get(tipo, 1000.0) else 0.0,
            "consumo_kwh": consumo if consumo <= CONSUMO_MAX_TIPO.get(tipo, 3e6) else 0.0,
            "batteria_kwh": numero(c.get("battery_kwh"), 0, 2000),
            "cer_attuale": attuale if isinstance(attuale, str) and len(attuale) <= 40 else None,
            "libero_dal": str(c.get("libero_dal") or "")[:10],
        })
    return out


def listini_concorrenti(obs: dict, nostro_id) -> list[tuple[str, dict, dict]]:
    hi = numero(limite(obs, "listino_max_eur_kwh", 0.3))
    out = []
    for x in come_lista(come_dict(obs.get("market")).get("cers")):
        x = come_dict(x)
        if not isinstance(x.get("id"), str) or x.get("id") == nostro_id:
            continue
        lst = {}
        for c in CATEGORIE:
            cat = come_dict(come_dict(x.get("listino")).get(c))
            lst[c] = {k: [numero(v, 0, hi) for v in (come_lista(cat.get(k)) + [0] * FASCE)[:FASCE]]
                      for k in ("immissione", "prelievo")}
        perm = come_dict(x.get("permanenza"))
        out.append((x["id"], lst, {c: numero(perm.get(f"{c}_eur_mese"), 0, 50) for c in CATEGORIE}))
    return out


def valore_listino(lst: dict, cat: str, imm: list[float], pre: list[float]) -> float:
    return sum(lst[cat]["immissione"][f] * imm[f] + lst[cat]["prelievo"][f] * pre[f] for f in range(FASCE))


def membri_attesi(a: analisi.Analisi, obs: dict, ctx: dict | None = None) -> list[dict]:
    fine = data(obs.get("tick_end")) or date.max
    cfg = config.da_contesto(ctx)
    vincolo = cfg.VINCOLO_GIORNI if (cfg.USA_APERTURA or cfg.finale) else PERMANENZA_MIN_GIORNI
    out = []
    for m in a.membri:
        p = a.profili.get(m["id"])
        if p is None:
            continue
        imm, pre = analisi.kwh_turno(p, a.giorni, a.rapporto_solare)
        dal = data(m.get("since"))
        out.append({
            "id": m["id"], "tipo": str(m.get("type")),
            "categoria": "impresa" if m.get("category") == "impresa" else "non_impresa",
            "immissione": imm, "prelievo": pre,
            "bloccato": bool(dal and dal + timedelta(days=vincolo) > fine),
        })
    return out


def costo_listino(listino, membri, cat=None) -> float:
    return sum(listino[m["categoria"]]["immissione"][f] * m["immissione"][f] + listino[m["categoria"]]["prelievo"][f] * m["prelievo"][f]
               for m in membri if cat is None or m["categoria"] == cat for f in range(FASCE))


def profili_tipo(a: analisi.Analisi, membri) -> dict[str, list[float]]:
    acc: dict[str, list[float]] = {}
    for m in membri:
        tot = sum(m["prelievo"])
        if tot > 1:
            v = acc.setdefault(m["tipo"], [0.0] * FASCE)
            for f in range(FASCE):
                v[f] += m["prelievo"][f] / tot
    return {t: [x / sum(v) for x in v] for t, v in acc.items() if sum(v) > 0}


def solare_fasce(obs: dict) -> list[float]:
    """Somma dell'indice solare previsto nel turno, per fascia."""
    out = [0.0] * FASCE
    for giorno in come_lista(come_dict(obs.get("forecast")).get("indice_solare")):
        for h, v in enumerate(come_lista(giorno)[:24]):
            x = analisi.valore(v)
            if x is not None and x <= 2:
                out[h // analisi.ORE_FASCIA] += x
    return out
