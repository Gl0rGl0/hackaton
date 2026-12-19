"""Lettura robusta (A4/A5): osservazioni sporcate a caso non fanno mai sollevare la strategia e, dopo
sicurezza.valida, passano il validatore severo. Nessuna rete.
Avvio: .venv/bin/python -m unittest discover -s tests -v   (N_SPORCHE=2000 nell'ambiente per la prova lunga)"""
import copy
import json
import math
import os
import random
import sys
import time
import unittest
from pathlib import Path

RADICE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RADICE))
sys.path.insert(1, str(RADICE / "tests" / "harness"))

from cer import config  # noqa: E402
from cer import contesto  # noqa: E402
from cer.osservazione import lettura  # noqa: E402
from cer import sicurezza  # noqa: E402
from cer import strategia  # noqa: E402
from fixtures import osservazione  # noqa: E402
from validatore import valida as severo  # noqa: E402

M1 = RADICE / "registrazioni" / "m261219-89cb5b"
MS = json.loads((M1 / "match_start.json").read_text()) if (M1 / "match_start.json").exists() else None
CFG = config.Config(USA_LETTURA=True, USA_PULIZIA=True)
SPAZZATURA = [None, "n/d", float("nan"), float("inf"), -5, -1e9, 1e15, [], {}, True, "", [1, "x"], {"a": 1}]
TESTI = ("nota", "avvisi", "motivo")


def _sporca(obs: dict, rnd: random.Random, n: int) -> dict:
    """n rotture a caso: scende per chiavi e indici e sostituisce (o toglie) un valore."""
    obs = copy.deepcopy(obs)
    for _ in range(n):
        nodo, prof = obs, rnd.randint(1, 6)
        for _ in range(prof):
            if isinstance(nodo, dict) and nodo:
                k = rnd.choice(list(nodo))
                if k in TESTI:
                    break
                figlio = nodo[k]
                if not isinstance(figlio, (dict, list)) or not figlio or rnd.random() < 0.25:
                    if rnd.random() < 0.15:
                        del nodo[k]
                    else:
                        nodo[k] = rnd.choice(SPAZZATURA)
                    break
                nodo = figlio
            elif isinstance(nodo, list) and nodo:
                i = rnd.randrange(len(nodo))
                figlio = nodo[i]
                if not isinstance(figlio, (dict, list)) or not figlio or rnd.random() < 0.25:
                    nodo[i] = rnd.choice(SPAZZATURA)
                    break
                nodo = figlio
            else:
                break
    return obs


def _basi(rnd: random.Random) -> list[dict]:
    out = [osservazione(t, 10, rnd, sporco=t % 3 == 0) for t in range(6)]
    for t in (0, 3, 11):
        f = M1 / f"tick_{t:03d}.json"
        if f.exists():
            o = json.loads(f.read_text())
            o["market"]["candidates"] = o["market"]["candidates"][:80]  # più veloce, stessa forma
            o["cer"]["members"] = o["cer"]["members"][:40]
            out.append(o)
    return out


def _gira(obs: dict, ms) -> tuple[dict, dict]:
    ctx = contesto.prepara(obs, ms, CFG)
    d = strategia.decide(obs, None, ctx)
    d = sicurezza.valida(d, obs, [], ctx)
    return d, ctx


def prova_sporche(n: int, seme: int = 11) -> dict:
    rnd = random.Random(seme)
    basi = _basi(rnd)
    errori, eccezioni, tmax = [], [], 0.0
    for i in range(n):
        base = basi[i % len(basi)]
        ms = MS if base.get("match_id") == "m261219-89cb5b" else None
        if i % len(basi) == 0:
            contesto.azzera()
            strategia._memoria.clear()
        sporca = _sporca(base, rnd, rnd.randint(1, 25))
        grezza = copy.deepcopy(sporca)
        t0 = time.time()
        try:
            d, _ = _gira(sporca, ms)
            json.dumps(d, allow_nan=False)
        except Exception as e:  # noqa: BLE001
            eccezioni.append(f"{i}: {e!r}")
            continue
        tmax = max(tmax, time.time() - t0)
        # limiti veri del server (quelli della base pulita), candidati come li ha visti l'agente
        vista = {**grezza, "limits": base.get("limits") or {}} if isinstance(grezza, dict) else {"limits": {}}
        mk = vista.get("market") if isinstance(vista.get("market"), dict) else {}
        cands = mk.get("candidates") if isinstance(mk.get("candidates"), list) else []
        vista["market"] = {"candidates": [c for c in cands if isinstance(c, dict) and isinstance(c.get("id"), str)]}
        e = severo(d, vista)
        if e:
            errori.append(f"{i}: {e[:3]}")
    return {"n": n, "errori": errori, "eccezioni": eccezioni, "tmax": tmax}


class Sporche(unittest.TestCase):
    def test_osservazioni_sporche(self):
        n = int(os.environ.get("N_SPORCHE", "200"))
        r = prova_sporche(n)
        self.assertEqual(r["eccezioni"], [], r["eccezioni"][:5])
        self.assertEqual(r["errori"], [], r["errori"][:5])

    def test_ostili_della_fixture(self):
        import fixtures
        contesto.azzera()
        for o in fixtures.scenari():
            d, ctx = _gira(copy.deepcopy(o), None)
            self.assertEqual(severo(d, o), [], o.get("tick"))

    def test_400_membri_sotto_un_secondo(self):
        f = M1 / "tick_011.json"
        if not f.exists():
            self.skipTest("registrazione della manche 1 assente")
        o = json.loads(f.read_text())
        membri = o["cer"]["members"]
        o["cer"]["members"] = [dict(membri[i % len(membri)], id=f"x{i:04d}") for i in range(400)]
        contesto.azzera()
        strategia._memoria.clear()
        t0 = time.time()
        d, _ = _gira(o, MS)
        self.assertLess(time.time() - t0, 1.0)
        self.assertEqual(severo(d, o), [])


class Normalizza(unittest.TestCase):
    def setUp(self):
        contesto.azzera()

    def _ctx(self):
        return {"cfg": CFG, "match_start": MS, "stato": {}}

    def test_ultimo_valido_e_default(self):
        ctx = self._ctx()
        o = osservazione(1, 10, random.Random(3))
        lettura.normalizza(o, ctx)
        rotta = copy.deepcopy(o)
        rotta["tick"] = 2
        rotta["cer"]["cash_cents"] = "n/d"
        rotta["cer"]["members"][0]["kwp"] = float("nan")
        rotta["limits"]["bonus_max_eur"] = -3
        rotta["cer"]["year_to_date"]["incentivo_maturato"] = 1.0  # cumulato in calo
        rotta["forecast"]["indice_solare"][1][12] = "x"
        n = lettura.normalizza(rotta, ctx)
        self.assertEqual(n["cer"]["cash_cents"], o["cer"]["cash_cents"])
        self.assertEqual(n["cer"]["members"][0]["kwp"], o["cer"]["members"][0]["kwp"])
        self.assertEqual(n["limits"]["bonus_max_eur"], o["limits"]["bonus_max_eur"])
        self.assertEqual(n["cer"]["year_to_date"]["incentivo_maturato"], o["cer"]["year_to_date"]["incentivo_maturato"])
        self.assertTrue(math.isfinite(n["forecast"]["indice_solare"][1][12]))
        self.assertTrue(ctx["anomalie"])
        self.assertGreaterEqual(ctx["anomalie_n"], 5)
        # senza memoria: default prudenti
        n2 = lettura.normalizza(rotta, {"stato": {}})
        self.assertEqual(n2["cer"]["cash_cents"], 0)
        self.assertNotIn("bonus_max_eur", n2["limits"])

    def test_testi_liberi_intatti(self):
        o = osservazione(3, 10, random.Random(4), ostile=True)
        n = lettura.normalizza(o, {"stato": {}})
        self.assertEqual(n["forecast"]["avvisi"], o["forecast"]["avvisi"])
        self.assertEqual([c.get("nota") for c in n["market"]["candidates"]],
                         [c.get("nota") for c in o["market"]["candidates"] if isinstance(c, dict)
                          and isinstance(c.get("id"), str)])

    def test_controlla_sul_posto(self):
        o = osservazione(4, 10, random.Random(5), sporco=True)
        ctx = self._ctx()
        an = lettura.controlla(o, ctx)
        self.assertTrue(an)
        self.assertTrue(all(isinstance(c.get("id"), str) for c in o["market"]["candidates"]))

    def test_non_dict(self):
        for x in (None, [], "x", 3):
            n = lettura.normalizza(x, {"stato": {}})
            self.assertIsInstance(n, dict)

    def test_limiti_match_start(self):
        if MS is None:
            self.skipTest("match_start assente")
        o = json.loads((M1 / "tick_005.json").read_text())
        self.assertNotIn("permanenza_max_eur_mese", o["limits"])
        lim = lettura.limiti(o, {"match_start": MS})
        self.assertEqual(lim["permanenza_max_eur_mese"], 20.0)
        self.assertEqual(lim["tipi_candidato"], o["limits"]["tipi_candidato"])
        self.assertEqual(lim["listino_max_eur_kwh"], o["limits"]["listino_max_eur_kwh"])
        # il turno vince su match_start, None nel turno non cancella
        o["limits"]["bonus_max_eur"] = 111.0
        o["limits"]["fido_eur"] = None
        lim = lettura.limiti(o, {"match_start": MS})
        self.assertEqual(lim["bonus_max_eur"], 111.0)
        self.assertEqual(lim["fido_eur"], MS["limits"]["fido_eur"])
        # tipi_candidato solo in cima a match_start
        ms2 = {**MS, "limits": {k: v for k, v in MS["limits"].items() if k != "tipi_candidato"}}
        self.assertEqual(lettura.limiti({}, {"match_start": ms2})["tipi_candidato"], MS["tipi_candidato"])
        self.assertEqual(lettura.limiti(None, {}), {})


if __name__ == "__main__":
    if "--lunga" in sys.argv:
        r = prova_sporche(2000)
        print(f"{r['n']} osservazioni: eccezioni {len(r['eccezioni'])}, errori validatore {len(r['errori'])}, "
              f"tempo max {r['tmax']:.2f}s", r["eccezioni"][:3], r["errori"][:3])
        sys.exit(1 if r["eccezioni"] or r["errori"] else 0)
    unittest.main()
