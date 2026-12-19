"""Stime imparate dalle partite registrate, al posto delle costanti fisse di strategia.py.

    .venv/bin/python apprendimento.py              # tutte le manche in registrazioni/
    .venv/bin/python apprendimento.py <cartella>   # altre registrazioni

1. Offerte: probabilità base che un candidato accetti, libero o già in un'altra CER (P_ACCETTA_*).
2. Dichiarazioni: quanto i candidati gonfiano kWp e consumi (SCONTO_DICHIARAZIONI).

Ogni stima è mescolata col valore attuale: con pochi dati resta vicina a quello.
`costanti()` restituisce valori pronti da usare, già dentro intervalli sicuri.
Legge solo numeri e id, mai i testi liberi. Spiegazione completa in apprendimento.md.
"""
from __future__ import annotations

import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

import analisi
from sicurezza import _d, _l, numero

REGISTRAZIONI = Path(__file__).parent / "registrazioni"

# valori di partenza: gli stessi di strategia.py (non importati, per evitare import circolari
# quando la strategia userà questo modulo)
ATTUALI = {"P_ACCETTA_LIBERO": 0.35, "P_ACCETTA_ALTRA_CER": 0.08, "SCONTO_DICHIARAZIONI": 0.8}
INTERVALLI = {"P_ACCETTA_LIBERO": (0.05, 0.8), "P_ACCETTA_ALTRA_CER": (0.01, 0.5),
              "SCONTO_DICHIARAZIONI": (0.4, 1.1)}
FORZA_OFFERTE = 10        # quante offerte "vale" il valore attuale
FORZA_DICHIARAZIONI = 5   # quante coppie dichiarato/vero "vale" il valore attuale
CONSUMATORI = ("famiglia_consumatrice", "pmi_consumatrice")  # per i prosumer il prelievo è al netto dell'autoconsumo
FASCE_BONUS = ((0, 30), (30, 60), (60, 1e9))
_cache: dict[Path, tuple[float, object]] = {}


def _leggi(p: Path):
    try:
        mt = p.stat().st_mtime
        if p in _cache and _cache[p][0] == mt:
            return _cache[p][1]
        dati = json.loads(p.read_text())
    except (OSError, ValueError):
        return None
    _cache[p] = (mt, dati)
    return dati


def _ids(x) -> set[str]:
    """Id da una lista di stringhe o di oggetti {id | candidate_id}."""
    out = set()
    for v in _l(x):
        if isinstance(v, str):
            out.add(v)
        elif isinstance(v, dict):
            for k in ("id", "candidate_id"):
                if isinstance(v.get(k), str):
                    out.add(v[k])
    return out


def _membri(obs: dict) -> dict[str, dict]:
    return {m["id"]: m for m in _l(_d(obs.get("cer")).get("members"))
            if isinstance(m, dict) and isinstance(m.get("id"), str)}


def _candidati(obs: dict) -> dict[str, dict]:
    return {c["id"]: c for c in _l(_d(obs.get("market")).get("candidates"))
            if isinstance(c, dict) and isinstance(c.get("id"), str)}


def _manche(cartella: Path) -> list[tuple[dict, dict]]:
    """[(osservazione, decisione)] in ordine di turno; decisione {} se manca."""
    out = []
    for f in sorted(cartella.glob("tick_*.json")):
        obs = _leggi(f)
        if isinstance(obs, dict):
            dec = _leggi(cartella / f.name.replace("tick_", "decisione_"))
            out.append((obs, dec if isinstance(dec, dict) else {}))
    return out


def fattore_bonus(bonus: float) -> float:
    """Lo stesso effetto del bonus usato in strategia.scegli_offerte: p = base * (1 + bonus/300)."""
    return 1 + bonus / 300


def _consumo_annuo(m: dict) -> float | None:
    p = analisi.profilo_membro(m)
    if p is None or not p.affidabile:
        return None
    return sum(p.pre) * analisi.ORE_FASCIA * 365  # p.pre: kWh medi per ora, per fascia


def stima(cartella: Path = REGISTRAZIONI, escludi: set[str] | None = None) -> dict:
    # per gruppo: [offerte, accettate, somma dei fattori bonus]
    gruppi = {"libero": [0, 0, 0.0], "altra_cer": [0, 0, 0.0]}
    per_tipo: dict[str, list] = defaultdict(lambda: [0, 0, 0.0])
    per_bonus: dict[str, list] = defaultdict(lambda: [0, 0, 0.0])
    in_attesa = 0
    kwp_r, cons_r, esempi = [], [], []

    cartelle = [p for p in sorted(cartella.iterdir()) if p.is_dir() and p.name not in (escludi or set())] \
        if cartella.is_dir() else []
    for c in cartelle:
        turni = _manche(c)
        dichiarati: dict[str, dict] = {}    # ultimo dato dichiarato da candidato, per id
        primo_turno: dict[str, int] = {}    # turno in cui un ex candidato compare come membro
        consumi: dict[str, list[float]] = defaultdict(list)
        membri_ultimi: dict[str, dict] = {}
        for i, (obs, dec) in enumerate(turni):
            cand = _candidati(obs)
            for cid, x in cand.items():
                dichiarati[cid] = x

            # 1. offerte di questo turno -> esito nell'osservazione successiva
            offerte = [o for o in _l(dec.get("offerte")) if isinstance(_d(o).get("candidate_id"), str)]
            if i + 1 >= len(turni):
                in_attesa += len(offerte)
            else:
                dopo = turni[i + 1][0]
                lt = _d(_d(dopo.get("cer")).get("last_tick"))
                entrati = _ids(lt.get("entrati")) | (set(_membri(dopo)) - set(_membri(obs)))
                for o in offerte:
                    cid, bonus = o["candidate_id"], numero(o.get("bonus_eur"))
                    x = cand.get(cid, {})
                    ok, f = int(cid in entrati), fattore_bonus(bonus)
                    lo, hi = next(fb for fb in FASCE_BONUS if fb[0] <= bonus < fb[1])
                    chiave_bonus = f"{lo:.0f}-{hi:.0f} €" if hi < 1e9 else f"oltre {lo:.0f} €"
                    for g in (gruppi["altra_cer" if x.get("cer_attuale") else "libero"],
                              per_tipo[str(x.get("type", "?"))[:40]], per_bonus[chiave_bonus]):
                        g[0] += 1
                        g[1] += ok
                        g[2] += f

            # 2. membri che erano candidati: dichiarato contro vero
            for mid, m in _membri(obs).items():
                if mid not in dichiarati:
                    continue
                primo_turno.setdefault(mid, i)
                membri_ultimi[mid] = m
                # la prima serie dopo l'ingresso copre solo parte del turno: la si salta
                if i > primo_turno[mid] and m.get("type") in CONSUMATORI:
                    v = _consumo_annuo(m)
                    if v:
                        consumi[mid].append(v)

        for mid, m in membri_ultimi.items():
            d = dichiarati[mid]
            kd, kv = numero(d.get("kwp")), numero(m.get("kwp"))
            cons_d = numero(d.get("consumo_annuo_stimato_kwh"))
            cons_v = statistics.median(consumi[mid]) if consumi[mid] else None
            if kd > 0 and kv > 0:
                kwp_r.append(kv / kd)
            if cons_d > 0 and cons_v:
                cons_r.append(cons_v / cons_d)
            if (kd > 0 and kv > 0) or (cons_d > 0 and cons_v):
                esempi.append({"manche": c.name, "id": mid, "tipo": str(m.get("type"))[:40], "kwp": [kd, kv],
                               "consumo": [round(cons_d), round(cons_v) if cons_v else None]})

    def riga(g, attuale=None):
        n, ok, fattori = g
        r = {"offerte": n, "accettate": ok, "p_dati": round(ok / n, 3) if n else None,
             # probabilità base, cioè senza l'effetto del bonus, confrontabile con la costante
             "p_base_dati": round(ok / fattori, 3) if fattori else None}
        if attuale is not None:
            r.update(p_attuale=attuale,
                     p_stimata=round((ok + attuale * FORZA_OFFERTE) / (fattori + FORZA_OFFERTE), 3))
        return r

    def rapporto(r):
        a = ATTUALI["SCONTO_DICHIARAZIONI"]
        n = len(r)
        st = round((n * statistics.median(r) + FORZA_DICHIARAZIONI * a) / (n + FORZA_DICHIARAZIONI), 3) if r else None
        return {"coppie": n, "mediana_dati": round(statistics.median(r), 3) if r else None, "attuale": a, "stimata": st}

    return {
        "manche": [p.name for p in cartelle],
        "offerte": {
            "libero": riga(gruppi["libero"], ATTUALI["P_ACCETTA_LIBERO"]),
            "altra_cer": riga(gruppi["altra_cer"], ATTUALI["P_ACCETTA_ALTRA_CER"]),
            "per_tipo": {k: riga(v) for k, v in sorted(per_tipo.items())},
            "per_bonus": {k: riga(v) for k, v in per_bonus.items()},
            "in_attesa_di_esito": in_attesa,
        },
        "dichiarazioni": {"kwp": rapporto(kwp_r), "consumo": rapporto(cons_r), "esempi": esempi[:10]},
    }


def costanti(cartella: Path = REGISTRAZIONI, escludi: set[str] | None = None) -> dict[str, float]:
    """Valori da usare al posto delle costanti di strategia.py, sempre dentro INTERVALLI.
    In caso di errore o senza dati restituisce i valori attuali."""
    out = dict(ATTUALI)
    try:
        s = stima(cartella, escludi)
    except Exception:  # noqa: BLE001  (dati imprevisti: meglio le costanti che un turno perso)
        return out
    o, d = s["offerte"], s["dichiarazioni"]
    candidati = {
        "P_ACCETTA_LIBERO": o["libero"]["p_stimata"],
        "P_ACCETTA_ALTRA_CER": o["altra_cer"]["p_stimata"],
        # kWp e consumi hanno lo stesso sconto in strategia: media pesata per numero di coppie
        "SCONTO_DICHIARAZIONI": _media_pesata([(d["kwp"]["stimata"], d["kwp"]["coppie"]),
                                               (d["consumo"]["stimata"], d["consumo"]["coppie"])]),
    }
    for k, v in candidati.items():
        if v is not None:
            lo, hi = INTERVALLI[k]
            out[k] = round(min(max(v, lo), hi), 3)
    return out


def _media_pesata(coppie: list[tuple[float | None, int]]) -> float | None:
    valide = [(v, n) for v, n in coppie if v is not None and n > 0]
    tot = sum(n for _, n in valide)
    return sum(v * n for v, n in valide) / tot if tot else None


def _pct(x) -> str:
    return "–" if x is None else f"{100 * x:.0f}%"


def stampa(s: dict) -> None:
    print(f"manche lette: {len(s['manche'])}  {', '.join(s['manche'])}")
    o = s["offerte"]
    print("\nOFFERTE  (accettate/fatte · tasso grezzo · probabilità base senza bonus · attuale → stima)")
    for k in ("libero", "altra_cer"):
        r = o[k]
        print(f"  {k:10s} {r['accettate']:3d}/{r['offerte']:<3d} · {_pct(r['p_dati']):>4s} · base {_pct(r['p_base_dati']):>4s}"
              f" · attuale {_pct(r['p_attuale'])} → stima {_pct(r['p_stimata'])}")
    for titolo, gruppo in (("per tipo", o["per_tipo"]), ("per bonus", o["per_bonus"])):
        if gruppo:
            print(f"  {titolo}: " + "  ".join(f"{k} {v['accettate']}/{v['offerte']}" for k, v in gruppo.items()))
    print(f"  offerte dell'ultimo turno, esito non ancora noto: {o['in_attesa_di_esito']}")
    print("\nDICHIARAZIONI  (vero / dichiarato: 0,8 = gonfiato del 25%)")
    for k in ("kwp", "consumo"):
        r = s["dichiarazioni"][k]
        med = "–" if r["mediana_dati"] is None else f"{r['mediana_dati']:.2f}"
        st = "–" if r["stimata"] is None else f"{r['stimata']:.2f}"
        print(f"  {k:8s} coppie {r['coppie']:3d}  mediana dati {med}  attuale {r['attuale']:.2f} → stima {st}")


if __name__ == "__main__":
    cartella = Path(sys.argv[1]) if len(sys.argv) > 1 else REGISTRAZIONI
    stampa(stima(cartella))
    print("\nCOSTANTI DA USARE:", costanti(cartella))
