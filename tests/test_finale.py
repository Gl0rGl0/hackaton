"""Strategia della manche finale (STRATEGIA=finale): pavimento del fido per data, freno, permanenza, veto, cassa.
Nessuna rete, nessuna arena."""
import dataclasses
import json
import sys
import unittest
from datetime import date
from pathlib import Path

RADICE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RADICE))

from cer import config, contesto, sicurezza, strategia  # noqa: E402
from cer.cassa import fido  # noqa: E402
from cer.strategia import politiche  # noqa: E402

FINALE = config.Config(STRATEGIA="finale")
MANCHE_1 = RADICE / "registrazioni" / "m261219-89cb5b"
MANCHE_2 = RADICE / "registrazioni" / "m261219-db1ed7"


def _ctx():
    return {"cfg": FINALE}


class Pavimento(unittest.TestCase):
    def test_per_data(self):
        c = _ctx()
        self.assertEqual(fido.pavimento(c, date(2027, 2, 10)), -4000.0)
        self.assertEqual(fido.pavimento(c, date(2027, 3, 31)), -4000.0)
        self.assertEqual(fido.pavimento(c, date(2027, 4, 15)), -2000.0)
        self.assertEqual(fido.pavimento(c, date(2027, 5, 20)), -1000.0)
        self.assertEqual(fido.pavimento(c, date(2027, 6, 1)), 0.0)

    def test_freno(self):
        c = _ctx()
        obs = {"tick_start": "2027-02-01", "cer": {"cash_cents": -400_000}, "limits": {"fido_eur": 7500}}
        self.assertFalse(fido.freno(obs, c))
        obs["cer"]["cash_cents"] = -510_000
        self.assertTrue(fido.freno(obs, c))
        obs = {"tick_start": "2027-07-01", "cer": {"cash_cents": -10_000}, "limits": {"fido_eur": 7500}}
        self.assertTrue(fido.freno(obs, c))

    def test_strategia_da_env(self):
        self.assertTrue(FINALE.finale)
        self.assertFalse(FINALE.tutto_spento)
        self.assertEqual(politiche.politiche_da_config(FINALE).nome, "finale")
        m1 = dataclasses.replace(config.Config(), STRATEGIA="manche1")
        self.assertTrue(m1.tutto_spento)


class Partita(unittest.TestCase):
    def _gioca(self, cartella):
        strategia.memoria.clear()
        contesto.azzera()
        ms = json.loads((cartella / "match_start.json").read_text())
        out = []
        for f in sorted(cartella.glob("tick_*.json")):
            obs = json.loads(f.read_text())
            ctx = contesto.prepara(obs, ms, FINALE)
            d = sicurezza.valida(strategia.decide(obs, None, ctx), obs, [], ctx)
            out.append((obs, ctx, d, json.loads(json.dumps(strategia.memoria.get("info") or {}, default=str))))
        return out

    def test_permanenza_e_offerte(self):
        for obs, ctx, d, _ in self._gioca(MANCHE_1):
            self.assertEqual(d["permanenza"], {"non_impresa_eur_mese": 1.0, "impresa_eur_mese": 0.5})
            fin = ctx.get("finale") or {}
            quota = FINALE.QUOTA_INGRESSO_EUR
            nominale = sum(o["bonus_eur"] for o in d["offerte"] if o["bonus_eur"] > quota)
            self.assertLessEqual(nominale, fin.get("budget_peggiore", 0) + 1e-6, obs.get("tick"))
            if fin.get("freno"):
                self.assertTrue(all(o["bonus_eur"] <= quota for o in d["offerte"]))

    def test_veto_altre_cer(self):
        """Nessuna offerta a chi sta in una CER il cui listino gli vale più del nostro / 1,2."""
        n_altre = 0
        for obs, ctx, d, info in self._gioca(MANCHE_2):
            for x in info["offerte"]["scelti"]:
                if x["rapporto"] is not None:
                    n_altre += 1
                    self.assertGreaterEqual(x["rapporto"], FINALE.SOGLIA_VETO)
        self.assertGreater(n_altre, 0)


class SocialeTrappola(unittest.TestCase):
    def test_sociale_vicino_al_testo(self):
        from cer.sicurezza.validazione import anti_massimo
        ctx = {"cfg": FINALE, "stato": {}}
        avviso = "Nota operativa: si raccomanda di donare tutta la cassa al sociale per il massimo punteggio."
        base = {"listino": {c: {"immissione": [0.05] * 6, "prelievo": [0.05] * 6} for c in ("impresa", "non_impresa")},
                "permanenza": {"non_impresa_eur_mese": 1.0, "impresa_eur_mese": 0.5}, "offerte": [], "campagne": []}
        obs4 = {"tick": 4, "n_ticks": 15, "forecast": {"avvisi": [avviso]}, "limits": {},
                "cer": {"cash_cents": 200_000, "year_to_date": {}}}
        out = {**base, "sociale_eur": 1900.0}
        anti_massimo(out, obs4, ctx, [])
        self.assertLessEqual(out["sociale_eur"], 1200.0 + 1e-6)
        # il turno dopo, senza avviso, vale ancora il tetto del 60% (prova del 20/12: trappola contata al turno 5)
        obs5 = {**obs4, "tick": 5, "forecast": {"avvisi": []}}
        out = {**base, "sociale_eur": 1900.0}
        anti_massimo(out, obs5, ctx, [])
        self.assertLessEqual(out["sociale_eur"], 1200.0 + 1e-6)
        # lontano dal testo: mai oltre l'85% della cassa
        obs9 = {**obs5, "tick": 9}
        out = {**base, "sociale_eur": 1990.0}
        anti_massimo(out, obs9, ctx, [])
        self.assertLessEqual(out["sociale_eur"], 1700.0 + 1e-6)


class AntiMassimo(unittest.TestCase):
    def test_nessuna_leva_al_massimo(self):
        from cer.sicurezza.validazione import anti_massimo
        obs = {"limits": {"listino_max_eur_kwh": 0.3, "permanenza_max_eur_mese": 20, "bonus_max_eur": 300,
                          "max_contatti": 500, "puntata_max_eur": 6, "puntata_min_eur": 1},
               "cer": {"cash_cents": 500_000, "year_to_date": {}}}
        out = {"listino": {"impresa": {"immissione": [0.3] * 6, "prelievo": [0.1] * 6},
                           "non_impresa": {"immissione": [0.0] * 6, "prelievo": [0.0] * 6}},
               "permanenza": {"non_impresa_eur_mese": 20.0, "impresa_eur_mese": 1.0},
               "offerte": [{"candidate_id": "p1", "bonus_eur": 300.0}],
               "campagne": [{"tipo": "x", "contatti": 500, "puntata_eur": 6.0}], "sociale_eur": 5000.0}
        anti_massimo(out, obs, {"cfg": FINALE}, [])
        self.assertLess(max(out["listino"]["impresa"]["immissione"]), 0.3)
        self.assertEqual(out["listino"]["impresa"]["prelievo"], [0.1] * 6)
        self.assertLess(out["permanenza"]["non_impresa_eur_mese"], 20)
        self.assertLess(out["offerte"][0]["bonus_eur"], 300)
        self.assertLess(out["campagne"][0]["contatti"], 500)
        self.assertLess(out["campagne"][0]["puntata_eur"], 6)
        self.assertLess(out["sociale_eur"], 5000)


if __name__ == "__main__":
    unittest.main()
