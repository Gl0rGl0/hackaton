"""Cruscotto della partita: legge registrazioni/ e la mostra nel browser.

    .venv/bin/python strumenti/cruscotto.py              # poi apri http://127.0.0.1:8770
    .venv/bin/python strumenti/cruscotto.py <cartella>   # altre registrazioni
"""
from __future__ import annotations

import json
import math
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # per importare cer dalla cartella strumenti
from cer.comuni import come_dict, come_lista, numero  # noqa: E402
from cer.percorsi import REGISTRAZIONI as _REGISTRAZIONI  # noqa: E402
from cer.sociale.minimo import sociale_minimo  # noqa: E402

QUI = Path(__file__).parent
REGISTRAZIONI = Path(sys.argv[1]) if len(sys.argv) > 1 else _REGISTRAZIONI
PORTA = 8770
NOME_OK = re.compile(r"[\w.\-]{1,80}")
_cache: dict[Path, tuple[float, dict]] = {}


def leggi(p: Path):
    try:
        mt = p.stat().st_mtime
    except OSError:
        return None
    if p in _cache and _cache[p][0] == mt:
        return _cache[p][1]
    try:
        dati = json.loads(p.read_text())
    except (OSError, ValueError):
        return None
    _cache[p] = (mt, dati)
    return dati


def ora_del_giorno(inizio, ora) -> int | None:
    """`ora` può essere un indice dall'inizio del turno o un timestamp ISO."""
    if isinstance(ora, str):
        try:
            return datetime.fromisoformat(ora.replace("Z", "+00:00")).hour
        except ValueError:
            return None
    n = numero(ora, default=-1)
    if n < 0:
        return None
    base = 0
    if isinstance(inizio, str):
        try:
            base = datetime.fromisoformat(inizio.replace("Z", "+00:00")).hour
        except ValueError:
            pass
    return (base + int(n)) % 24


def energia(membri: list[dict]) -> dict:
    """Energia condivisa del turno precedente, ricalcolata ora per ora dalle serie dei membri."""
    imm, pre = defaultdict(float), defaultdict(float)
    ore_giorno: dict = {}
    righe_scartate = 0
    for m in membri:
        s = come_dict(m.get("last_tick_kwh"))
        viste = set()
        for r in come_lista(s.get("serie")):
            if not isinstance(r, list) or len(r) < 3 or isinstance(r[0], (list, dict)) or r[0] in viste:
                righe_scartate += 1
                continue
            i, p = numero(r[1], default=-1), numero(r[2], default=-1)
            if i < 0 or p < 0 or i > 1e5 or p > 1e5:
                righe_scartate += 1
                continue
            viste.add(r[0])
            imm[r[0]] += i
            pre[r[0]] += p
            ore_giorno.setdefault(r[0], ora_del_giorno(s.get("inizio"), r[0]))
    prof_i, prof_p, conta = [0.0] * 24, [0.0] * 24, [0] * 24
    for k, h in ore_giorno.items():
        if h is not None:
            prof_i[h] += imm[k]
            prof_p[h] += pre[k]
            conta[h] += 1
    media = lambda v: [round(v[h] / conta[h], 2) if conta[h] else None for h in range(24)]  # noqa: E731
    return {
        "immessa_kwh": round(sum(imm.values()), 1),
        "prelevata_kwh": round(sum(pre.values()), 1),
        "condivisa_kwh": round(sum(min(imm[k], pre[k]) for k in imm), 1),
        "profilo_immessa": media(prof_i),
        "profilo_prelevata": media(prof_p),
        "righe_scartate": righe_scartate,
    }


def listino_di(x) -> dict:
    nonimp = come_dict(come_dict(x).get("non_impresa"))
    return {k: [numero(v) for v in come_lista(nonimp.get(k))[:6]] for k in ("immissione", "prelievo")}


def media_altri(cers: list) -> dict:
    out = {}
    for k in ("immissione", "prelievo"):
        serie = [listino_di(come_dict(c).get("listino"))[k] for c in cers]
        serie = [s for s in serie if len(s) == 6]
        out[k] = [round(sum(s[f] for s in serie) / len(serie), 4) for f in range(6)] if serie else None
    return out


def testo(x, n=200) -> str:
    return x[:n] if isinstance(x, str) else json.dumps(x, ensure_ascii=False)[:n]


def turno(cartella: Path, f: Path) -> dict | None:
    obs = leggi(f)
    if not isinstance(obs, dict):
        return None
    t = f.stem.split("_")[1]
    dec = come_dict(leggi(cartella / f"decisione_{t}.json"))
    diario = come_dict(leggi(cartella / f"diario_{t}.json"))
    cer, lt = come_dict(obs.get("cer")), come_dict(come_dict(obs.get("cer")).get("last_tick"))
    membri = [m for m in come_lista(cer.get("members")) if isinstance(m, dict)]
    ytd = {k: v for k, v in come_dict(cer.get("year_to_date")).items()
           if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)}
    entrati, usciti = lt.get("entrati"), come_lista(lt.get("usciti"))
    offerte = come_lista(dec.get("offerte"))
    campagne = come_lista(dec.get("campagne"))
    return {
        "tick": int(numero(obs.get("tick"))),
        "inizio": testo(obs.get("tick_start"), 30),
        "cassa": numero(cer.get("cash_cents"), -math.inf) / 100,
        "debito": numero(cer.get("debt_cents")) / 100,
        "fido": numero(come_dict(obs.get("limits")).get("fido_eur"), default=7500),
        "membri": len(membri),
        "membri_per_tipo": dict(Counter(testo(m.get("type"), 40) for m in membri)),
        "kwp": round(sum(numero(m.get("kwp"), 0, 1000) for m in membri), 1),
        "ytd": ytd,
        "sociale_minimo_mancante": round(max(0.0, sociale_minimo(obs) - numero(dec.get("sociale_eur"))), 2),
        "entrati": len(entrati) if isinstance(entrati, list) else int(numero(entrati)),
        "usciti": len(usciti),
        "motivi_uscita": [testo(come_dict(u).get("motivo")) for u in usciti][:10],
        "esito_offerte": testo(lt.get("offerte"), 300),
        "esito_campagne": testo(lt.get("campagne"), 300),
        "candidati": len(come_lista(come_dict(obs.get("market")).get("candidates"))),
        "listino_nostro": listino_di(dec.get("listino") or cer.get("listino")),
        "listino_altri": media_altri(come_lista(come_dict(obs.get("market")).get("cers"))),
        "dec_sociale": numero(dec.get("sociale_eur")),
        "dec_offerte": len(offerte),
        "dec_offerte_eur": round(sum(numero(come_dict(o).get("bonus_eur")) for o in offerte), 2),
        "dec_campagne": len(campagne),
        "dec_campagne_eur": round(sum(numero(come_dict(c).get("contatti")) * numero(come_dict(c).get("puntata_eur"))
                                      for c in campagne), 2),
        "fonte": testo(diario.get("fonte") or ("?" if not dec else "codice"), 20),
        "note": [testo(n) for n in come_lista(diario.get("note"))],
        "gemini": testo(come_dict(diario.get("gemini")).get("motivazione"), 300) if diario.get("gemini") else "",
        "errore": testo(diario.get("gemini_errore") or diario.get("errore") or "", 200),
        **energia(membri),
    }


def manche() -> list[dict]:
    if not REGISTRAZIONI.is_dir():
        return []
    out = [{"id": p.name, "turni": len(list(p.glob("tick_*.json"))), "agg": p.stat().st_mtime}
           for p in REGISTRAZIONI.iterdir() if p.is_dir()]
    return sorted(out, key=lambda m: -m["agg"])


def dati_manche(mid: str) -> dict | None:
    cartella = REGISTRAZIONI / mid
    if not NOME_OK.fullmatch(mid) or not cartella.is_dir():
        return None
    ms = come_dict(leggi(cartella / "match_start.json"))
    turni = [t for t in (turno(cartella, f) for f in sorted(cartella.glob("tick_*.json"))) if t]
    return {"id": mid, "n_ticks": ms.get("n_ticks"), "kind": testo(ms.get("kind", ""), 30),
            "timeout_s": ms.get("timeout_s"), "turni": turni}


class Gestore(BaseHTTPRequestHandler):
    def do_GET(self):  # noqa: N802
        if self.path in ("/", "/index.html"):
            return self.invia(200, (QUI / "cruscotto.html").read_bytes(), "text/html; charset=utf-8")
        if self.path == "/api/manche":
            return self.json(manche())
        if self.path.startswith("/api/manche/"):
            d = dati_manche(self.path.rsplit("/", 1)[1])
            return self.json(d) if d else self.invia(404, b"{}", "application/json")
        self.invia(404, b"non trovato", "text/plain")

    def json(self, x):
        self.invia(200, json.dumps(x, ensure_ascii=False).encode(), "application/json")

    def invia(self, codice, corpo: bytes, tipo: str):
        self.send_response(codice)
        self.send_header("Content-Type", tipo)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(corpo)

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    print(f"cruscotto su http://127.0.0.1:{PORTA}  (registrazioni: {REGISTRAZIONI})")
    ThreadingHTTPServer(("127.0.0.1", PORTA), Gestore).serve_forever()
