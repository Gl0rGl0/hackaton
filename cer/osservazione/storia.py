"""Pacchetto E: storia del match, registro delle persone, apertura e fase, segnali S1-S5, piano B e avversari.

Cosa scrive in ctx (solo con USA_STORIA; lo chiama contesto.prepara prima di strategia.decide):
  storia     Storia: .turni (un record compatto per turno, vedi _applica), .registro, .apertura
  registro   dict id -> {"tipo", "categoria", "kwp", "consumo_kwh", "cer", "libero_dal", "visto_tick",
             "primo_tick", "offerte": [{"tick", "bonus", "esito": "accettata"|"rifiutata"|"in_corso"}], "nostro"}
  apertura   {"aperto", "data" (fine del vincolo iniziale, ISO), "turno_apertura", "data_apertura"}
  fase       "preparazione" | "presa" | "tenuta" | "marketing" | "finale"
  segnali    {"S1".."S5": {"valore", "allarme", "attivo", ...}, "piano_b": [azioni], "avversari": {...}}
             allarme = condizione del turno; attivo = allarme anche al turno prima (filtro dal rumore).
             Il piano B si accende solo su segnali attivi e solo a mercato aperto.

Persistenza: <cartella base>/<match_id>/storia.json, scrittura atomica (tmp + os.replace). La cartella base è
ctx["stato"]["E_cartella"] se c'è, altrimenti CARTELLA_BASE (registrazioni/ accanto al codice, dove agente.py
salva tick e decisioni). Senza cartella esplicita non si scrive se decisione_<tick>.json esiste già: vuol dire
che si sta rigiocando una partita registrata (prova_locale) e le registrazioni non vanno toccate.
Se il processo riparte a metà partita la storia si ricarica da storia.json e i turni mancanti si rigiocano
dai file tick_XXX/decisione_XXX (ricostruisci).

Le fasi si ricavano dai dati (date del calendario, since/libero_dal), mai dal numero del turno.
Nessun testo libero (nota, avvisi, motivo) viene letto o copiato. Nessuna funzione pubblica solleva eccezioni.
"""
from __future__ import annotations

import json
import logging
import math
import os
from datetime import date, timedelta
from pathlib import Path

from cer import config
from cer.comuni import CATEGORIE, FASCE, come_dict, come_lista, data, numero
from cer.percorsi import REGISTRAZIONI

log = logging.getLogger("storia")

CARTELLA_BASE = REGISTRAZIONI
NOME_FILE = "storia.json"
VERSIONE = 1

# Profili di riferimento per confrontare listini (quota dei kWh per fascia 0-4 ... 20-24). Sono forme, non
# misure di uno scenario: consumo di un'azienda (lo stesso profilo di riserva di mercato.PROFILO_CONSUMO)
# e immissione solare.
PROFILO_CONSUMO = (0.12, 0.13, 0.19, 0.19, 0.18, 0.19)
PROFILO_SOLARE = (0.0, 0.05, 0.40, 0.42, 0.13, 0.0)
MESE_PRIMAVERA = 3            # da marzo (primavera meteorologica) la cassa positiva apre il marketing

# soglie dei segnali (sezione 6 del piano)
S1_MIN_OFFERTE, S1_SOGLIA = 8, 0.30
S2_SOGLIA, S2_TURNI_DOPO_APERTURA = 0.20, 3
S3_SOGLIA = 1.0
S5_MIN_OFFERTE, S5_SOGLIA, S5_RIFERIMENTO = 8, 0.20, 0.5
DIFFICOLTA_FIDUCIA, DIFFICOLTA_TAGLIO = 0.35, 0.25
LIVELLO_MIN = 0.05            # sotto questa somma di prezzi un listino è "a zero": un taglio da lì non conta


# ------------------------------------------------------------------ piccoli strumenti


def _iso(d: date | None) -> str | None:
    return d.isoformat() if d else None


def _tick(obs: dict, default: int = -1) -> int:
    t = numero(come_dict(obs).get("tick"), lo=-1, hi=1e6, default=default)
    return int(t)


def _mediana(v: list[float]) -> float | None:
    v = sorted(x for x in v if isinstance(x, (int, float)) and math.isfinite(x))
    if not v:
        return None
    n = len(v)
    return v[n // 2] if n % 2 else (v[n // 2 - 1] + v[n // 2]) / 2


def _azienda(tipo) -> bool:
    """Industrie e PMI (non i produttori), riconosciute dal nome del tipo."""
    t = str(tipo or "")
    return "industria" in t or t.startswith("pmi")


def _categoria_tipo(tipo, registro: dict | None = None) -> str:
    t = str(tipo or "")
    if t.startswith("famiglia"):
        return "non_impresa"
    if _azienda(t):
        return "impresa"
    if registro:  # produttori: la categoria più frequente fra quelli visti
        n = {c: 0 for c in CATEGORIE}
        for r in registro.values():
            if r.get("tipo") == t and r.get("categoria") in n:
                n[r["categoria"]] += 1
        if n["non_impresa"] > n["impresa"]:
            return "non_impresa"
    return "impresa"


def _listino(x, hi: float) -> dict:
    out = {}
    for c in CATEGORIE:
        cat = come_dict(come_dict(x).get(c))
        out[c] = {k: [round(numero(v, 0.0, hi), 5) for v in (come_lista(cat.get(k)) + [0] * FASCE)[:FASCE]]
                  for k in ("immissione", "prelievo")}
    return out


def _permanenza(x) -> dict:
    p = come_dict(x)
    return {c: round(numero(p.get(f"{c}_eur_mese"), 0.0, 1e4), 4) for c in CATEGORIE}


def _pesi(tipo) -> tuple[tuple, tuple]:
    t = str(tipo or "")
    zero = (0.0,) * FASCE
    if "produttore" in t:
        return PROFILO_SOLARE, zero
    if "prosumer" in t:
        return tuple(x / 2 for x in PROFILO_SOLARE), tuple(x / 2 for x in PROFILO_CONSUMO)
    return zero, PROFILO_CONSUMO


def _valore(lst: dict, perm: dict | None, tipo, cat: str, kwh_mese: float | None = None) -> float:
    """€/kWh medi che un listino dà a un membro di quel tipo (profilo di riferimento); con kwh_mese noto la
    permanenza mensile entra come €/kWh in più."""
    imm_w, pre_w = _pesi(tipo)
    lc = come_dict(come_dict(lst).get(cat))
    imm, pre = come_lista(lc.get("immissione")), come_lista(lc.get("prelievo"))
    v = sum(imm_w[f] * numero(imm[f] if f < len(imm) else 0) + pre_w[f] * numero(pre[f] if f < len(pre) else 0)
            for f in range(FASCE))
    if kwh_mese and kwh_mese > 0 and perm:
        v += numero(come_dict(perm).get(cat)) / kwh_mese
    return v


def _livello(lst: dict, cat: str) -> float:
    lc = come_dict(come_dict(lst).get(cat))
    return sum(numero(x) for k in ("immissione", "prelievo") for x in come_lista(lc.get(k)))


def _match_start(ctx) -> dict:
    return come_dict(come_dict(ctx).get("match_start"))


def _n_ticks(obs: dict, ms: dict) -> int | None:
    n = numero(come_dict(obs).get("n_ticks"), 0, 1e5, 0) or numero(ms.get("n_ticks"), 0, 1e5, 0)
    return int(n) if n >= 1 else None


def _turni_finali(n: int, cfg: config.Config) -> int:
    return max(2, int(round(cfg.TURNI_FINALI_FRAZIONE * n)))


def _data_vincolo(obs: dict, ms: dict, cfg: config.Config) -> date | None:
    """Fine del vincolo iniziale: libero_dal dei membri se il server lo manda (il più frequente), altrimenti
    la data di fondazione (since più vecchio dei membri, o inizio del calendario) più VINCOLO_GIORNI."""
    membri = [m for m in come_lista(come_dict(come_dict(obs).get("cer")).get("members")) if isinstance(m, dict)]
    liberi = [d for d in (data(m.get("libero_dal")) for m in membri) if d]
    if liberi:
        return max(set(liberi), key=lambda d: (liberi.count(d), -d.toordinal()))
    since = [d for d in (data(m.get("since")) for m in membri) if d]
    base = min(since) if since else None
    if base is None:
        cal = [c for c in come_lista(ms.get("calendar")) if isinstance(c, dict)]
        base = data(cal[0].get("from")) if cal else None
    return base + timedelta(days=cfg.VINCOLO_GIORNI) if base else None


def _candidati_altre_cer(obs: dict) -> bool:
    nostro = come_dict(come_dict(obs).get("cer")).get("id")
    for c in come_lista(come_dict(come_dict(obs).get("market")).get("candidates")):
        cer = come_dict(c).get("cer_attuale")
        if isinstance(cer, str) and cer and cer != nostro:
            return True
    return False


# ------------------------------------------------------------------ la storia

class Storia:
    """Storia del match: un record per turno (vedi _applica), registro delle persone, apertura."""

    def __init__(self, match_id=None):
        self.match_id = match_id
        self.turni: list[dict] = []
        self.registro: dict[str, dict] = {}
        self.apertura: dict = {"aperto": False, "data": None, "turno_apertura": None, "data_apertura": None}
        self.marketing_dal: int | None = None

    def ultimo(self) -> dict | None:
        return self.turni[-1] if self.turni else None

    def turno(self, tick: int) -> dict | None:
        for r in reversed(self.turni):
            if r.get("tick") == tick:
                return r
        return None

    def to_dict(self) -> dict:
        return {"versione": VERSIONE, "match_id": self.match_id, "turni": self.turni, "registro": self.registro,
                "apertura": self.apertura, "marketing_dal": self.marketing_dal}

    @classmethod
    def da_dict(cls, x: dict) -> "Storia":
        s = cls(x.get("match_id"))
        s.turni = [r for r in come_lista(x.get("turni")) if isinstance(r, dict) and isinstance(r.get("tick"), int)]
        s.registro = {k: v for k, v in come_dict(x.get("registro")).items() if isinstance(v, dict)}
        s.apertura.update(come_dict(x.get("apertura")))
        md = x.get("marketing_dal")
        s.marketing_dal = md if isinstance(md, int) else None
        return s


def _voce(reg: dict, pid: str, tick: int) -> dict:
    r = reg.get(pid)
    if r is None:
        r = reg[pid] = {"tipo": None, "categoria": None, "kwp": 0.0, "consumo_kwh": 0.0, "cer": None,
                        "libero_dal": None, "visto_tick": tick, "primo_tick": tick, "offerte": [], "nostro": False}
    return r


def _applica(st: Storia, obs: dict, ms: dict, cfg: config.Config) -> dict:
    """Aggiunge il turno di obs alla storia e al registro. Deterministica: la usano sia il turno dal vivo sia
    ricostruisci, così la storia ricostruita è identica."""
    obs = come_dict(obs)
    cer = come_dict(obs.get("cer"))
    mercato = come_dict(obs.get("market"))
    hi = numero(come_dict(obs.get("limits")).get("listino_max_eur_kwh"), 0.0, 10.0, 0.0) \
        or numero(come_dict(ms.get("limits")).get("listino_max_eur_kwh"), 0.0, 10.0, 0.0) or 1.0
    tick = _tick(obs)
    if tick < 0:
        tick = (st.turni[-1]["tick"] + 1) if st.turni else 0
    inizio = data(obs.get("tick_start"))
    nostro = cer.get("id") if isinstance(cer.get("id"), str) else ms.get("cer_id")
    reg = st.registro

    # stesso turno ripassato (riavvio, doppia chiamata): si rifà il record tenendo la decisione già registrata
    decisione_vecchia = None
    while st.turni and st.turni[-1]["tick"] >= tick:
        r = st.turni.pop()
        if r["tick"] == tick:
            decisione_vecchia = r.get("decisione")
    prec = st.ultimo()

    # 1. esiti delle offerte del turno prima
    lt = come_dict(cer.get("last_tick"))
    esiti = {}
    for o in come_lista(lt.get("offerte")):
        o = come_dict(o)
        pid, e = o.get("candidate_id"), o.get("esito")
        if isinstance(pid, str) and e in ("accettata", "rifiutata", "in_corso"):
            esiti[pid] = e
    if prec is not None:
        for o in come_lista(come_dict(prec.get("decisione")).get("offerte")):
            if o.get("id") in esiti:
                o["esito"] = esiti[o["id"]]
        for pid, e in esiti.items():
            for o in come_lista(come_dict(reg.get(pid)).get("offerte")):
                if o.get("tick") == prec["tick"]:
                    o["esito"] = e

    # 2. entrati e usciti (mai il motivo)
    entrati, usciti = [], []
    data_cambio = data(prec.get("da")) if prec else None
    data_cambio = data_cambio or inizio
    for x in come_lista(lt.get("entrati")):
        x = come_dict(x)
        if isinstance(x.get("id"), str):
            da = x.get("da") if isinstance(x.get("da"), str) else None
            entrati.append({"id": x["id"], "da": da, "bonus": round(numero(x.get("bonus_eur"), 0, 1e6), 2)})
    for x in come_lista(lt.get("usciti")):
        x = come_dict(x)
        if isinstance(x.get("id"), str):
            verso = x.get("verso") if isinstance(x.get("verso"), str) else None
            usciti.append({"id": x["id"], "verso": verso})
            r = _voce(reg, x["id"], tick)
            r["nostro"], r["cer"] = False, verso
            if data_cambio:
                r["libero_dal"] = _iso(data_cambio + timedelta(days=cfg.VINCOLO_GIORNI))

    # 3. candidati
    n_cand, con_cer, cand_tipo = 0, 0, {}
    for c in come_lista(mercato.get("candidates")):
        c = come_dict(c)
        pid = c.get("id")
        if not isinstance(pid, str):
            continue
        n_cand += 1
        r = _voce(reg, pid, tick)
        tipo = c.get("type") if isinstance(c.get("type"), str) else r.get("tipo")
        cand_tipo[str(tipo)] = cand_tipo.get(str(tipo), 0) + 1
        cer_att = c.get("cer_attuale") if isinstance(c.get("cer_attuale"), str) and c.get("cer_attuale") else None
        con_cer += cer_att is not None
        r.update({"tipo": tipo,
                  "categoria": c.get("category") if c.get("category") in CATEGORIE else r.get("categoria"),
                  "kwp": round(numero(c.get("kwp"), 0, 1e5, r.get("kwp") or 0.0), 3),
                  "consumo_kwh": round(numero(c.get("consumo_annuo_stimato_kwh"), 0, 1e8, r.get("consumo_kwh") or 0.0), 1),
                  "cer": cer_att, "visto_tick": tick, "nostro": bool(cer_att and cer_att == nostro)})
        ld = data(c.get("libero_dal"))
        if ld:
            r["libero_dal"] = _iso(ld)

    # 4. nostri membri
    per_tipo, presenti = {}, set()
    for m in come_lista(cer.get("members")):
        m = come_dict(m)
        pid = m.get("id")
        if not isinstance(pid, str):
            continue
        presenti.add(pid)
        r = _voce(reg, pid, tick)
        tipo = m.get("type") if isinstance(m.get("type"), str) else r.get("tipo")
        per_tipo[str(tipo)] = per_tipo.get(str(tipo), 0) + 1
        r.update({"tipo": tipo,
                  "categoria": m.get("category") if m.get("category") in CATEGORIE else r.get("categoria"),
                  "kwp": round(numero(m.get("kwp"), 0, 1e5, r.get("kwp") or 0.0), 3),
                  "cer": nostro, "visto_tick": tick, "nostro": True})
        ld = data(m.get("libero_dal"))
        dal = data(m.get("since"))
        if ld:
            r["libero_dal"] = _iso(ld)
        elif dal:
            r["libero_dal"] = _iso(dal + timedelta(days=cfg.VINCOLO_GIORNI))
    if presenti:  # chi era nostro e non c'è più (uscita non riportata): non è più nostro
        for pid, r in reg.items():
            if r.get("nostro") and pid not in presenti:
                r["nostro"] = False
                if r.get("cer") == nostro:
                    r["cer"] = None

    # 5. fotografia delle CER (anche la nostra)
    cers = {}
    for x in come_lista(mercato.get("cers")):
        x = come_dict(x)
        if isinstance(x.get("id"), str):
            cers[x["id"]] = {"listino": _listino(x.get("listino"), hi), "perm": _permanenza(x.get("permanenza")),
                             "membri": int(numero(x.get("members"), 0, 1e6)),
                             "fiducia": round(numero(x.get("fiducia"), 0, 1, 0.5), 4),
                             "reputazione": round(numero(x.get("reputazione_sociale"), 0, 1), 4)}
    if nostro and nostro not in cers and isinstance(cer.get("listino"), dict):
        cers[nostro] = {"listino": _listino(cer.get("listino"), hi), "perm": _permanenza(cer.get("permanenza")),
                        "membri": len(presenti), "fiducia": None, "reputazione": None}

    # 6. apertura del mercato
    ap = st.apertura
    if not ap.get("data"):
        ap["data"] = _iso(_data_vincolo(obs, ms, cfg))
    if not ap.get("aperto"):
        dv = data(ap.get("data"))
        if _candidati_altre_cer(obs) or (inizio and dv and inizio >= dv):
            ap.update(aperto=True, turno_apertura=tick, data_apertura=_iso(inizio))

    ytd = come_dict(cer.get("year_to_date"))
    fc = come_dict(obs.get("forecast"))
    sole = sum(numero(v, 0, 2) for g in come_lista(fc.get("indice_solare")) for v in come_lista(g)[:24])
    rec = {
        "tick": tick, "da": _iso(inizio), "a": _iso(data(obs.get("tick_end"))), "nostro_id": nostro,
        "noi": {"cassa": round(numero(cer.get("cash_cents"), -1e12, 1e12) / 100, 2),
                "debito": round(numero(cer.get("debt_cents"), 0, 1e12) / 100, 2),
                "membri": len(presenti), "per_tipo": per_tipo,
                "incentivo_ytd": round(numero(ytd.get("incentivo_maturato"), 0, 1e9), 2),
                "condivisa_ytd": round(numero(ytd.get("energia_condivisa_kwh"), 0, 1e10), 1),
                "sociale_ytd": round(numero(ytd.get("sociale"), 0, 1e9), 2)},
        "esiti": {"entrati": entrati, "usciti": usciti,
                  "offerte": [{"id": k, "esito": v} for k, v in sorted(esiti.items())]},
        "cer": cers,
        "candidati": {"n": n_cand, "con_cer": con_cer, "per_tipo": cand_tipo},
        "meteo": {"sole": round(sole, 2), "n_eventi": len(come_lista(fc.get("eventi")))},
    }
    if decisione_vecchia is not None:
        rec["decisione"] = decisione_vecchia
    rec["fase"] = _fase(st, rec, obs, ms, cfg)
    st.turni.append(rec)
    rec["segnali"] = _segnali_turno(st, rec)
    return rec


def _fase(st: Storia, rec: dict, obs: dict, ms: dict, cfg: config.Config) -> str:
    tick, inizio = rec["tick"], data(rec.get("da"))
    n = _n_ticks(obs, ms)
    if n and tick >= n - _turni_finali(n, cfg):
        return "finale"
    ap = st.apertura
    if not ap.get("aperto"):
        return "preparazione"
    da = data(ap.get("data_apertura"))
    if da and inizio:
        presa = inizio < da + timedelta(days=cfg.VINCOLO_GIORNI)
    else:  # date mancanti: durata del vincolo in turni dal calendario
        giorni = numero(ms.get("tick_days"), 1, 366, 0)
        presa = bool(giorni) and (tick - (ap.get("turno_apertura") or tick)) * giorni < cfg.VINCOLO_GIORNI
    if presa:
        return "presa"
    if st.marketing_dal is not None and st.marketing_dal <= tick:
        return "marketing"
    if rec["noi"]["cassa"] - rec["noi"]["debito"] > 0 and inizio and inizio.month >= MESE_PRIMAVERA:
        st.marketing_dal = tick
        return "marketing"
    return "tenuta"


def _registra(st: Storia, obs: dict, decisione: dict, previsioni: dict | None = None) -> None:
    obs, decisione = come_dict(obs), come_dict(decisione)
    tick = _tick(obs)
    rec = st.turno(tick) if tick >= 0 else st.ultimo()
    if rec is None:
        return
    reg = st.registro
    hi = 10.0
    lst = _listino(decisione.get("listino"), hi)
    offerte = []
    for o in come_lista(decisione.get("offerte")):
        o = come_dict(o)
        pid = o.get("candidate_id")
        if not isinstance(pid, str):
            continue
        bonus = round(numero(o.get("bonus_eur"), 0, 1e6), 2)
        r = _voce(reg, pid, rec["tick"])
        r["offerte"] = [x for x in r["offerte"] if x.get("tick") != rec["tick"]]
        r["offerte"].append({"tick": rec["tick"], "bonus": bonus, "esito": "in_corso"})
        tipo, origine = r.get("tipo"), r.get("cer")
        cat = r.get("categoria") if r.get("categoria") in CATEGORIE else _categoria_tipo(tipo, reg)
        vantaggio = None
        if origine and origine in rec["cer"]:
            v_or = _valore(rec["cer"][origine]["listino"], None, tipo, cat)
            if v_or > 1e-9:
                vantaggio = round(min(99.0, _valore(lst, None, tipo, cat) / v_or), 3)
        voce = {"id": pid, "bonus": bonus, "tipo": tipo, "cer": origine, "kwp": r.get("kwp"),
                "consumo_kwh": r.get("consumo_kwh"), "vantaggio": vantaggio, "esito": "in_corso"}
        p = come_dict(previsioni).get(pid)
        if isinstance(p, (int, float)) and not isinstance(p, bool) and math.isfinite(p):
            voce["p"] = round(min(max(float(p), 0.0), 1.0), 4)
        offerte.append(voce)
    campagne = []
    for c in come_lista(decisione.get("campagne")):
        c = come_dict(c)
        campagne.append({"tipo": c.get("tipo") if isinstance(c.get("tipo"), str) else None,
                         "contatti": int(numero(c.get("contatti"), 0, 1e6)),
                         "puntata_eur": round(numero(c.get("puntata_eur"), 0, 1e4), 2)})
    rec["decisione"] = {"offerte": offerte, "listino": lst, "permanenza": _permanenza(decisione.get("permanenza")),
                        "sociale": round(numero(decisione.get("sociale_eur"), 0, 1e9), 2), "campagne": campagne,
                        "bonus_totale": round(sum(o["bonus"] for o in offerte), 2)}


# ------------------------------------------------------------------ segnali

def _kwh_mese_aziende(reg: dict) -> float | None:
    m = _mediana([r.get("consumo_kwh") for r in reg.values() if _azienda(r.get("tipo")) and (r.get("consumo_kwh") or 0) > 0])
    return m / 12 if m else None


def _valori_azienda(rec: dict, reg: dict) -> tuple[float, float, str | None]:
    """(nostro, miglior concorrente, chi) per un'azienda tipo: prelievo con profilo d'azienda + permanenza."""
    q = _kwh_mese_aziende(reg)
    nostro, best, chi = 0.0, 0.0, None
    for cid, x in sorted(rec["cer"].items()):
        v = _valore(x["listino"], x["perm"], "pmi_consumatrice", "impresa", q)
        if cid == rec.get("nostro_id"):
            nostro = v
        elif v > best:
            best, chi = v, cid
    return nostro, best, chi


def _segnali_turno(st: Storia, rec: dict) -> dict:
    """Segnali grezzi del turno (salvati nel record, così il filtro sui 2 turni sopravvive a un riavvio)."""
    reg, turni = st.registro, st.turni
    out = {}

    # S1: offerte ad aziende accettate su risolte, nelle decisioni dei 2 turni prima
    acc = tot = 0
    for r in turni[-3:-1]:
        for o in come_lista(come_dict(r.get("decisione")).get("offerte")):
            if _azienda(o.get("tipo")) and o.get("esito") in ("accettata", "rifiutata"):
                tot += 1
                acc += o["esito"] == "accettata"
    v1 = round(acc / tot, 4) if tot else None
    out["S1"] = {"valore": v1, "n": tot, "allarme": bool(tot >= S1_MIN_OFFERTE and v1 < S1_SOGLIA)}

    # S2: nostre industrie+PMI su tutte quelle viste nel registro
    viste = [r for r in reg.values() if _azienda(r.get("tipo"))]
    nostre = sum(1 for r in viste if r.get("nostro"))
    v2 = round(nostre / len(viste), 4) if viste else None
    ta = st.apertura.get("turno_apertura")
    out["S2"] = {"valore": v2, "nostre": nostre, "viste": len(viste),
                 "allarme": bool(v2 is not None and ta is not None and rec["tick"] - ta >= S2_TURNI_DOPO_APERTURA
                                 and v2 < S2_SOGLIA)}

    # S3: valore del nostro listino per un'azienda tipo / miglior concorrente (mediana di 2 turni)
    nostro, best, chi = _valori_azienda(rec, reg)
    if best > 1e-9:
        r3 = min(10.0, nostro / best)
    else:
        r3 = 1.0 if nostro <= 1e-9 else 10.0
    rapporti = [r3] + [come_dict(come_dict(r.get("segnali")).get("S3")).get("rapporto") for r in turni[-2:-1]]
    v3 = _mediana(rapporti)
    out["S3"] = {"valore": round(v3, 4), "rapporto": round(r3, 4), "nostro_eur_kwh": round(nostro, 5),
                 "miglior_eur_kwh": round(best, 5), "miglior_cer": chi, "allarme": bool(v3 < S3_SOGLIA)}

    # S4: aziende entrate e uscite nel turno chiuso
    ent = sum(1 for x in rec["esiti"]["entrati"] if _azienda(come_dict(reg.get(x["id"])).get("tipo")))
    usc = sum(1 for x in rec["esiti"]["usciti"] if _azienda(come_dict(reg.get(x["id"])).get("tipo")))
    out["S4"] = {"valore": ent - usc, "entrate": ent, "uscite": usc, "allarme": usc > ent}

    # S5: accettazioni previste vs vere sulle offerte risolte ora. Senza previsioni (ctx["previsione_offerte"]
    # non fornito) si mostra lo scarto dal riferimento 0,5 ma senza allarme.
    ris = [o for o in come_lista(come_dict(turni[-2].get("decisione")).get("offerte")) if o.get("esito") in ("accettata", "rifiutata")] \
        if len(turni) >= 2 else []
    con_p = [o for o in ris if isinstance(o.get("p"), (int, float))]
    if len(con_p) >= S5_MIN_OFFERTE:
        err = abs(sum(o["esito"] == "accettata" for o in con_p) - sum(o["p"] for o in con_p)) / len(con_p)
        out["S5"] = {"valore": round(err, 4), "n": len(con_p), "riferimento": "previsioni",
                     "allarme": err > S5_SOGLIA}
    else:
        v5 = round(sum(o["esito"] == "accettata" for o in ris) / len(ris) - S5_RIFERIMENTO, 4) if ris else None
        out["S5"] = {"valore": v5, "n": len(ris), "riferimento": "0,5 senza previsioni", "allarme": False}
    return out


def _avversari(st: Storia) -> dict:
    rec = st.ultimo()
    if rec is None:
        return {}
    reg, nostro_id = st.registro, rec.get("nostro_id")
    tipi = sorted({str(r.get("tipo")) for r in reg.values() if isinstance(r.get("tipo"), str)})
    miglior = {}
    for t in tipi:
        cat = _categoria_tipo(t, reg)
        q = _mediana([r.get("consumo_kwh") for r in reg.values() if r.get("tipo") == t and (r.get("consumo_kwh") or 0) > 0])
        q = q / 12 if q and "produttore" not in t else None
        best, chi, nostro = 0.0, None, 0.0
        for cid, x in sorted(rec["cer"].items()):
            v = _valore(x["listino"], x["perm"], t, cat, q)
            if cid == nostro_id:
                nostro = v
            elif v > best:
                best, chi = v, cid
        miglior[t] = {"cer": chi, "valore": round(best, 5), "nostro": round(nostro, 5)}

    def conta(chiave, campo, solo_aziende):
        out = {}
        for r in st.turni:
            for x in r["esiti"][chiave]:
                c = x.get(campo)
                if c and (not solo_aziende or _azienda(come_dict(reg.get(x["id"])).get("tipo"))):
                    out[c] = out.get(c, 0) + 1
        return dict(sorted(out.items(), key=lambda kv: (-kv[1], kv[0])))

    rep = sorted(((cid, x.get("reputazione")) for cid, x in rec["cer"].items() if x.get("reputazione") is not None),
                 key=lambda kv: (-kv[1], kv[0]))
    difficolta, motivi = [], {}
    precedenti = [r for r in st.turni[-3:-1]]
    for cid, x in sorted(rec["cer"].items()):
        if cid == nostro_id:
            continue
        m = []
        if x.get("fiducia") is not None and x["fiducia"] < DIFFICOLTA_FIDUCIA:
            m.append("fiducia")
        for cat in CATEGORIE:
            prima = [_livello(r["cer"][cid]["listino"], cat) for r in precedenti if cid in r["cer"]]
            if prima and max(prima) > LIVELLO_MIN and _livello(x["listino"], cat) < (1 - DIFFICOLTA_TAGLIO) * max(prima):
                m.append(f"taglio_{cat}")
        if m:
            difficolta.append(cid)
            motivi[cid] = m
    return {"miglior_valore_per_tipo": miglior,
            "ci_prendono": conta("usciti", "verso", False), "prendiamo_da": conta("entrati", "da", False),
            "ci_prendono_aziende": conta("usciti", "verso", True),
            "prendiamo_da_aziende": conta("entrati", "da", True),
            "reputazione": [[c, v] for c, v in rep],
            "in_difficolta": difficolta, "in_difficolta_motivi": motivi}


def _tetto_impresa(rec: dict, cfg: config.Config) -> float | None:
    """€/kWh oltre cui un listino imprese non conviene: QUOTA_MAX_AL_MEMBRO della tariffa media (incentivo
    maturato su energia condivisa dell'anno)."""
    inc, kwh = rec["noi"]["incentivo_ytd"], rec["noi"]["condivisa_ytd"]
    return cfg.QUOTA_MAX_AL_MEMBRO * inc / kwh if inc > 0 and kwh > 0 else None


def segnali(st: Storia, cfg: config.Config | None = None) -> dict:
    """Segnali S1-S5 con il filtro dei 2 turni, piano B e avversari, dallo stato della storia."""
    cfg = cfg or config.C
    rec = st.ultimo()
    if rec is None:
        return {}
    prima = come_dict(st.turni[-2].get("segnali")) if len(st.turni) >= 2 else {}
    out = {}
    for k in ("S1", "S2", "S3", "S4", "S5"):
        s = dict(come_dict(come_dict(rec.get("segnali")).get(k)))
        s["attivo"] = bool(s.get("allarme") and come_dict(prima.get(k)).get("allarme"))
        out[k] = s
    piano = []
    if st.apertura.get("aperto"):
        if out["S1"]["attivo"] or out["S3"]["attivo"]:
            piano.append("rilancio")
        if out["S2"]["attivo"]:
            piano.append("seconda_finestra")
            tetto = _tetto_impresa(rec, cfg)
            if tetto is not None and out["S3"].get("miglior_eur_kwh", 0) > tetto:
                piano.append("cambio_mix")
        if out["S4"]["attivo"]:
            piano.append("difesa_rafforzata")
        if out["S5"]["attivo"]:
            piano.append("prudenza")
    out["piano_b"] = piano
    out["avversari"] = _avversari(st)
    return out


# ------------------------------------------------------------------ persistenza

def _cartella(ctx, match_id) -> tuple[Path, bool]:
    base = come_dict(come_dict(ctx).get("stato")).get("E_cartella")
    esplicita = bool(base)
    return Path(base or CARTELLA_BASE) / str(match_id or "senza_match"), esplicita


def _salva(st: Storia, ctx, tick: int) -> None:
    try:
        cart, esplicita = _cartella(ctx, st.match_id)
        if not esplicita and tick >= 0 and (cart / f"decisione_{tick:03d}.json").exists():
            return  # partita registrata che si sta rigiocando: non si tocca
        cart.mkdir(parents=True, exist_ok=True)
        tmp = cart / f".{NOME_FILE}.{os.getpid()}.tmp"
        tmp.write_text(json.dumps(st.to_dict(), ensure_ascii=False, separators=(",", ":")))
        os.replace(tmp, cart / NOME_FILE)
    except Exception:  # noqa: BLE001  (salvare non deve mai far perdere il turno)
        log.exception("storia: salvataggio fallito")


def _leggi(f: Path):
    try:
        return json.loads(f.read_text())
    except Exception:  # noqa: BLE001
        return None


def _tick_file(f: Path) -> int:
    try:
        return int(f.stem.split("_")[1])
    except (IndexError, ValueError):
        return -1


def _completa(st: Storia, cartella: Path, fino_a: int | None, ms: dict, cfg: config.Config) -> Storia:
    """Rigioca dai file tick_XXX/decisione_XXX i turni oltre l'ultimo della storia (e prima di fino_a)."""
    ultimo = st.turni[-1]["tick"] if st.turni else -1
    if st.turni and "decisione" not in st.turni[-1]:
        dec = _leggi(cartella / f"decisione_{ultimo:03d}.json")
        if isinstance(dec, dict):
            _registra(st, {"tick": ultimo}, dec)
    for f in sorted(cartella.glob("tick_*.json"), key=_tick_file):
        k = _tick_file(f)
        if k <= ultimo or (fino_a is not None and k >= fino_a):
            continue
        obs = _leggi(f)
        if not isinstance(obs, dict):
            continue
        obs.setdefault("tick", k)
        if st.match_id is None:
            st.match_id = obs.get("match_id")
        _applica(st, obs, ms, cfg)
        dec = _leggi(cartella / f"decisione_{k:03d}.json")
        if isinstance(dec, dict):
            _registra(st, obs, dec)
    return st


def ricostruisci(cartella, fino_a: int | None = None, cfg: config.Config | None = None,
                 match_start: dict | None = None) -> Storia:
    """Storia ricostruita dai file di una partita (tick_XXX, decisione_XXX, match_start), turni < fino_a."""
    try:
        cartella = Path(cartella)
        cfg = cfg or config.C
        ms = come_dict(match_start) or come_dict(_leggi(cartella / "match_start.json"))
        st = Storia(ms.get("match_id"))
        return _completa(st, cartella, fino_a, ms, cfg)
    except Exception:  # noqa: BLE001
        log.exception("storia: ricostruzione fallita")
        return Storia()


def _carica(match_id, tick: int, ctx, ms: dict, cfg: config.Config) -> Storia:
    """Storia del match all'avvio del processo: da storia.json, completata dai file dei turni mancanti."""
    st = Storia(match_id)
    if tick <= 0:
        return st
    try:
        cart, _ = _cartella(ctx, match_id)
        x = _leggi(cart / NOME_FILE)
        if isinstance(x, dict) and x.get("versione") == VERSIONE and x.get("match_id") == match_id:
            st = Storia.da_dict(x)
            st.turni = [r for r in st.turni if r["tick"] < tick]
        ms = ms or come_dict(_leggi(cart / "match_start.json"))
        return _completa(st, cart, tick, ms, cfg)
    except Exception:  # noqa: BLE001
        log.exception("storia: caricamento fallito, riparto da zero")
        return Storia(match_id)


# ------------------------------------------------------------------ interfaccia per contesto

def aggiorna(obs: dict, ctx: dict) -> None:
    """Aggiorna storia e registro con l'osservazione e scrive in ctx: storia, registro, fase, apertura, segnali."""
    if not isinstance(ctx, dict):
        return
    cfg = config.da_contesto(ctx, config.C)
    if not cfg.USA_STORIA:
        return
    try:
        obs = come_dict(obs)
        stato = ctx.setdefault("stato", {})
        if not isinstance(stato, dict):
            stato = ctx["stato"] = {}
        ms = _match_start(ctx)
        mid = obs.get("match_id") or ms.get("match_id")
        tick = _tick(obs)
        st = stato.get("E_storia")
        if not isinstance(st, Storia) or st.match_id != mid:
            st = _carica(mid, tick, ctx, ms, cfg)
            stato["E_storia"] = st
        rec = _applica(st, obs, ms, cfg)
        sg = segnali(st, cfg)
        ap = st.apertura
        ctx.update(storia=st, registro=st.registro, fase=rec["fase"], segnali=sg,
                   apertura={"aperto": bool(ap.get("aperto")), "data": ap.get("data"),
                             "turno_apertura": ap.get("turno_apertura"), "data_apertura": ap.get("data_apertura")})
        _salva(st, ctx, rec["tick"])
    except Exception as e:  # noqa: BLE001  (la storia non deve mai far perdere il turno)
        log.exception("storia: aggiornamento fallito")
        ctx.setdefault("errori", []).append(f"storia.aggiorna: {e!r}"[:200])


def registra_decisione(obs: dict, decisione: dict, ctx: dict) -> None:
    """Ricorda la decisione inviata (offerte con bonus, tipo, CER d'origine e vantaggio di listino; listino,
    permanenza, sociale, campagne) per misurarne l'esito al turno dopo. Se ctx["previsione_offerte"] è un dict
    id -> probabilità di accettazione, la previsione viene salvata con l'offerta e alimenta S5."""
    if not isinstance(ctx, dict) or not config.da_contesto(ctx, config.C).USA_STORIA:
        return
    try:
        st = come_dict(ctx.get("stato")).get("E_storia")
        if not isinstance(st, Storia):
            return
        _registra(st, obs, decisione, ctx.get("previsione_offerte"))
        _salva(st, ctx, _tick(come_dict(obs)))
    except Exception as e:  # noqa: BLE001
        log.exception("storia: registrazione della decisione fallita")
        ctx.setdefault("errori", []).append(f"storia.registra_decisione: {e!r}"[:200])


def registro(ctx: dict) -> dict:
    """Registro delle persone: id -> {tipo, categoria, kwp, consumo_kwh, cer, libero_dal, visto_tick,
    primo_tick, offerte: [{tick, bonus, esito}], nostro}."""
    r = come_dict(ctx).get("registro")
    return r if isinstance(r, dict) else {}


def mercato_aperto(obs: dict, ctx: dict) -> bool:
    """Senza storia: il mercato è aperto quando fra i candidati compare qualcuno con cer_attuale di un'altra
    CER, o quando tick_start è dalla data di fine del vincolo iniziale in poi."""
    try:
        obs = come_dict(obs)
        if _candidati_altre_cer(obs):
            return True
        inizio = data(obs.get("tick_start"))
        dv = _data_vincolo(obs, _match_start(ctx), config.da_contesto(ctx, config.C))
        return bool(inizio and dv and inizio >= dv)
    except Exception:  # noqa: BLE001
        log.exception("storia: mercato_aperto fallito")
        return False


def fase_da_calendario(obs: dict, ctx: dict) -> str | None:
    """Stima della fase senza storia: finale negli ultimi max(2, round(TURNI_FINALI_FRAZIONE × n_ticks)) turni,
    preparazione prima dell'apertura del mercato, altrimenti None (la decide la storia)."""
    try:
        obs, cfg = come_dict(obs), config.da_contesto(ctx, config.C)
        tick, n = _tick(obs), _n_ticks(obs, _match_start(ctx))
        if n and tick >= 0 and tick >= n - _turni_finali(n, cfg):
            return "finale"
        if not mercato_aperto(obs, ctx):
            return "preparazione"
        return None
    except Exception:  # noqa: BLE001
        log.exception("storia: fase_da_calendario fallita")
        return None
