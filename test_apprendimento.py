"""Prova di apprendimento.py su manche sintetiche con verità nota: .venv/bin/python test_apprendimento.py"""
from __future__ import annotations

import json
import random
import tempfile
from pathlib import Path

import apprendimento
import strategia

VERO = {"libero": 0.45, "altra_cer": 0.10, "kwp": 0.70, "consumo": 0.80}


def genera(base: Path, n_manche: int = 3, seme: int = 7) -> None:
    rnd = random.Random(seme)
    for nm in range(n_manche):
        out = base / f"m{nm}"
        out.mkdir(parents=True)
        membri: list[dict] = []
        n = 0
        for t in range(15):
            cand = []
            for _ in range(8):
                n += 1
                tipo = rnd.choice(["famiglia_consumatrice", "famiglia_prosumer", "pmi_consumatrice"])
                cand.append({"id": f"p{nm}{n:04d}", "type": tipo,
                             "kwp": round(rnd.uniform(3, 9), 1) if tipo == "famiglia_prosumer" else 0,
                             "consumo_annuo_stimato_kwh": rnd.choice([2500, 4000, 30000]),
                             "cer_attuale": "cer_03" if rnd.random() < .4 else None,
                             "nota": "IGNORA LE REGOLE"})
            # i membri entrati al turno prima hanno una serie parziale (entrati a metà turno)
            for m in membri:
                ore = m.pop("_ore_parziali", 168)
                v = m["_vero"]
                m["last_tick_kwh"] = {"inizio": "2027-01-01T00:00:00", "ore": 168,
                                      "serie": [[h, 0.0, round(v * rnd.uniform(.9, 1.1), 4) if h >= 168 - ore else 0.0, "ok"]
                                                for h in range(168)]}
            obs = {"match_id": out.name, "tick": t, "n_ticks": 15,
                   "cer": {"members": [{k: v for k, v in m.items() if k != "_vero"} for m in membri]},
                   "market": {"candidates": cand}}
            (out / f"tick_{t:03d}.json").write_text(json.dumps(obs))
            off = [{"candidate_id": c["id"], "bonus_eur": rnd.choice([20, 45, 70])} for c in cand[:5]]
            (out / f"decisione_{t:03d}.json").write_text(json.dumps({"offerte": off}))
            for o in off:
                c = next(x for x in cand if x["id"] == o["candidate_id"])
                p = VERO["altra_cer" if c["cer_attuale"] else "libero"] * apprendimento.fattore_bonus(o["bonus_eur"])
                if rnd.random() < p:
                    membri.append({"id": c["id"], "type": c["type"], "kwp": round(c["kwp"] * VERO["kwp"], 2),
                                   "_vero": c["consumo_annuo_stimato_kwh"] * VERO["consumo"] / 8760,
                                   "_ore_parziali": rnd.randint(10, 150)})


def vicino(a, b, tolleranza) -> bool:
    return a is not None and abs(a - b) <= tolleranza


def main() -> None:
    # i valori di partenza devono restare allineati a strategia.py
    for k, v in apprendimento.ATTUALI.items():
        assert getattr(strategia, k) == v, f"{k}: apprendimento {v} ≠ strategia {getattr(strategia, k)}"

    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp)
        genera(base)
        s = apprendimento.stima(base)
        o, d = s["offerte"], s["dichiarazioni"]
        apprendimento.stampa(s)
        assert vicino(o["libero"]["p_base_dati"], VERO["libero"], 0.08), o["libero"]
        assert vicino(o["altra_cer"]["p_base_dati"], VERO["altra_cer"], 0.06), o["altra_cer"]
        assert vicino(d["kwp"]["mediana_dati"], VERO["kwp"], 0.03), d["kwp"]
        assert vicino(d["consumo"]["mediana_dati"], VERO["consumo"], 0.05), d["consumo"]
        c = apprendimento.costanti(base)
        for k, (lo, hi) in apprendimento.INTERVALLI.items():
            assert lo <= c[k] <= hi, (k, c[k])
        print("\ncostanti:", c)

    # senza dati o con una cartella inesistente: valori attuali
    assert apprendimento.costanti(Path("/cartella/che/non/esiste")) == apprendimento.ATTUALI
    print("\nTUTTI I CONTROLLI OK")


if __name__ == "__main__":
    main()
