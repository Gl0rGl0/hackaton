"""Esegui con python3 dati/analisi/confronta.py (dalla radice del repo)."""
import json
import sys
from collections import defaultdict
from dataclasses import fields, replace
from pathlib import Path
from statistics import mean

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
from cer import config, contesto, sicurezza, strategia

TUTTI = config.Config(**{f.name: True for f in fields(config.Config) if f.name.startswith("USA_") and f.name != "USA_CONDIVISIONE"})


def leggi(cartella, nome):
    return json.loads((cartella / (nome + ".json")).read_text())


def serie(cartella, tipo):
    return [leggi(cartella, f"{tipo}_{t:03}") for t in range(25)]


def esiti(cartella):
    obs = serie(cartella, "tick")
    gruppi = defaultdict(list)
    for t, d in enumerate(serie(cartella, "decisione")[:-1]):
        mercato = {c["id"]: c for c in obs[t]["market"]["candidates"]}
        ultimo = obs[t+1]["cer"]["last_tick"]
        esito = {e["candidate_id"]: e["esito"] for e in ultimo["offerte"]}
        for x in d["offerte"]:
            i = x["candidate_id"]
            c = mercato[i]
            bonus = x["bonus_eur"]
            origine = "altra CER" if c["cer_attuale"] else "libero"
            fascia = "≤20" if bonus <= 20 else "≤60" if bonus <= 60 else ">60"
            for k in ("totale", origine, origine+" "+fascia, c["type"]):
                gruppi[k].append((bonus, esito[i] == "accettata"))
    for k, dati in sorted(gruppi.items()):
        print(k, sum(ok for _, ok in dati), "/", len(dati), "bonus medio", round(mean(b for b, _ in dati), 2))


def replay(cartella, cfg):
    """Stessi stati e proposte registrate, senza simulare la reazione dei membri."""
    contesto.azzera()
    strategia.memoria.clear()
    ms = leggi(cartella, "match_start")
    risultati = []
    for o, g in zip(serie(cartella, "tick"), serie(cartella, "diario")):
        ctx = contesto.prepara(o, ms, cfg)
        d = strategia.decide(o, None, ctx)
        if g.get("gemini"):
            d = strategia.decide(o, g["gemini"], ctx)
        d = sicurezza.valida(d, o, [], ctx)
        contesto.dopo_decisione(o, d, ctx)
        assert not ctx.get("errori"), ctx["errori"]
        risultati.append(d)
    return risultati


if __name__ == "__main__":
    for mid in ("89cb5b", "db1ed7"):
        cartella = ROOT / "registrazioni" / ("m261219-" + mid)
        print(mid)
        esiti(cartella)
        reali = serie(cartella, "decisione")
        for nome, cfg in [("M1", config.Config()), ("M2", TUTTI),
                          ("senza crisi", replace(TUTTI, USA_CRISI=False)),
                          ("senza apertura", replace(TUTTI, USA_APERTURA=False)),
                          ("senza furto", replace(TUTTI, USA_FURTO=False))]:
            ds = replay(cartella, cfg)
            uguali = sum(x == y for x, y in zip(reali, ds))
            prezzi = [round(mean(d["listino"][cat]["prelievo"][3] for d in ds[:24]), 5)
                      for cat in ("non_impresa", "impresa")]
            print(nome, uguali, "identiche, premi 12-16", prezzi, "offerte", sum(len(d["offerte"]) for d in ds[:24]), flush=True)
