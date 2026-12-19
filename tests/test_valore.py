"""Test offline di valore.in_avanti (tabella per tipo e stagione, scalata sulla taglia)."""
import json
import sys
import unittest
from pathlib import Path

RADICE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RADICE))

from cer.offerte import valore  # noqa: E402

MS = RADICE / "registrazioni" / "m261219-89cb5b" / "match_start.json"


class InAvanti(unittest.TestCase):
    def setUp(self):
        self.ctx = {"match_start": json.loads(MS.read_text())} if MS.exists() else {}

    def test_stagioni_industria(self):
        if not self.ctx:
            self.skipTest("match_start assente")
        v = {d: valore.tipico("piccola_industria", self.ctx, d)["incentivo_eur"]
             for d in ("2027-01-31", "2027-05-01", "2027-08-31", "2027-10-31")}
        self.assertAlmostEqual(v["2027-01-31"], 5100, delta=150)
        self.assertAlmostEqual(v["2027-05-01"], 4200, delta=150)
        self.assertAlmostEqual(v["2027-08-31"], 1400, delta=100)
        self.assertAlmostEqual(v["2027-10-31"], 300, delta=60)

    def test_ordine_tipi_e_taglia(self):
        if not self.ctx:
            self.skipTest("match_start assente")
        d = "2027-01-01"
        t = {k: valore.tipico(k, self.ctx, d)["incentivo_eur"] for k in valore.TABELLA_MESE}
        self.assertGreater(t["piccola_industria"], t["produttore_immissione_totale"])
        self.assertGreater(t["produttore_immissione_totale"], t["pmi_consumatrice"])
        self.assertGreater(t["pmi_consumatrice"], t["pmi_prosumer"])
        self.assertGreater(t["pmi_prosumer"], t["famiglia_consumatrice"])
        grande = valore.in_avanti({"tipo": "pmi_consumatrice", "consumo_kwh": 37080, "dal": d}, self.ctx)
        self.assertAlmostEqual(grande["incentivo_eur"], 2 * t["pmi_consumatrice"], delta=5)
        r = valore.in_avanti({"tipo": "piccola_industria", "consumo_kwh": 158000, "dal": "2027-02-01"}, self.ctx)
        self.assertEqual(len(r["per_periodo"]), 23)  # dal turno che contiene il 1° febbraio
        self.assertGreater(r["kwh_condivisi"], 0)

    def test_senza_calendario_e_dati_rotti(self):
        r = valore.in_avanti({"tipo": "piccola_industria", "consumo_kwh": 158000, "dal": "2030-07-01"}, {})
        self.assertAlmostEqual(r["incentivo_eur"], 2800, delta=60)  # luglio-dicembre fino al 31/12
        for p in (None, {}, {"tipo": 3, "kwp": "x", "consumo_kwh": float("nan"), "dal": "boh"}):
            self.assertEqual(valore.in_avanti(p, None)["incentivo_eur"], 0.0)


if __name__ == "__main__":
    unittest.main()
