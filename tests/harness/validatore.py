"""Validatore severo della decisione, scritto dalle regole del README (tutto o niente)."""
import math

CHIAVI = {"listino", "permanenza", "offerte", "campagne", "sociale_eur", "tick", "nonce", "usage"}


def _num(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def valida(d, obs, con_sdk=False):
    err = []
    lim = obs.get("limits") or {}
    if not isinstance(d, dict):
        return ["non e' un oggetto"]
    extra = set(d) - CHIAVI
    if extra:
        err.append(f"campi extra {extra}")
    for k in ("listino", "permanenza"):
        if k not in d:
            err.append(f"manca {k}")
    if con_sdk:
        if not isinstance(d.get("tick"), int):
            err.append("tick mancante")
        n = d.get("nonce")
        if not (isinstance(n, str) and 1 <= len(n) <= 64):
            err.append("nonce non valido")
    lmax = lim.get("listino_max_eur_kwh")
    L = d.get("listino")
    if not isinstance(L, dict) or set(L) != {"non_impresa", "impresa"}:
        err.append(f"listino categorie {list(L) if isinstance(L, dict) else L}")
    else:
        for c, v in L.items():
            if not isinstance(v, dict) or set(v) != {"immissione", "prelievo"}:
                err.append(f"listino.{c} chiavi")
                continue
            for k, s in v.items():
                if not (isinstance(s, list) and len(s) == 6 and all(_num(x) for x in s)):
                    err.append(f"listino.{c}.{k} non 6 numeri: {s}")
                elif any(x < 0 or (lmax is not None and x > lmax) for x in s):
                    err.append(f"listino.{c}.{k} fuori range: {s}")
    P = d.get("permanenza")
    pmax = lim.get("permanenza_max_eur_mese")
    if not isinstance(P, dict) or set(P) != {"non_impresa_eur_mese", "impresa_eur_mese"}:
        err.append("permanenza chiavi")
    else:
        for k, v in P.items():
            if not _num(v) or v < 0 or (pmax is not None and v > pmax):
                err.append(f"permanenza.{k}={v}")
    ids = {c.get("id") for c in ((obs.get("market") or {}).get("candidates") or []) if isinstance(c, dict)}
    off = d.get("offerte", [])
    if not isinstance(off, list):
        err.append("offerte non lista")
    else:
        if lim.get("max_offerte") is not None and len(off) > lim["max_offerte"]:
            err.append("troppe offerte")
        visti = set()
        for o in off:
            if not isinstance(o, dict) or set(o) != {"candidate_id", "bonus_eur"}:
                err.append(f"offerta forma {o}")
                continue
            if o["candidate_id"] not in ids:
                err.append(f"candidate_id inesistente {o['candidate_id']}")
            if o["candidate_id"] in visti:
                err.append("offerta duplicata")
            visti.add(o["candidate_id"])
            b = o["bonus_eur"]
            if not _num(b) or b < 0 or (lim.get("bonus_max_eur") is not None and b > lim["bonus_max_eur"]):
                err.append(f"bonus {b}")
    camp = d.get("campagne", [])
    if not isinstance(camp, list):
        err.append("campagne non lista")
    else:
        tipi = set(lim.get("tipi_candidato") or [])
        visti = set()
        for c in camp:
            if not isinstance(c, dict) or set(c) != {"tipo", "contatti", "puntata_eur"}:
                err.append(f"campagna forma {c}")
                continue
            if c["tipo"] not in tipi or c["tipo"] in visti:
                err.append(f"campagna tipo {c['tipo']}")
            visti.add(c["tipo"])
    s = d.get("sociale_eur", 0)
    if not _num(s) or s < 0:
        err.append(f"sociale {s}")
    return err
