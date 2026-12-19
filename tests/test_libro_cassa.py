"""Conto di cassa a ciclo chiuso (libro_cassa.py): (a) cassa ricostruita al centesimo; (b) con le decisioni
giocate il modello riproduce premi e sociale veri entro l'1-2% e la cassa simulata coincide con quella vera."""
import sys
import unittest
from pathlib import Path

RADICE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RADICE))

from cer import config  # noqa: E402
from cer.cassa import libro_cassa as lc  # noqa: E402

REG = RADICE / "registrazioni"
MANCHE_1 = REG / "m261219-89cb5b"
PARTITE = ["m261219-89cb5b", "m261219-ec47e3", "m261219-373c76", "m261219-732fa4"]


def _partite():
    return [REG / p for p in PARTITE if (REG / p).exists()]


class Ricostruzione(unittest.TestCase):
    def test_al_centesimo(self):
        for cart in _partite():
            with self.subTest(partita=cart.name):
                r = lc.ricostruisci(cart)
                self.assertGreater(r["turni"], 10)
                self.assertEqual(r["max_differenza_cent"], 0, [x for x in r["righe"] if x["differenza"]][:3])

    def test_sociale_versato_uguale_al_deciso(self):
        for cart in _partite():
            with self.subTest(partita=cart.name):
                for x in lc.ricostruisci(cart)["righe"][1:]:
                    self.assertAlmostEqual(x["sociale_versato_eur"], x["sociale_deciso_prima_eur"], places=2)


class ModelloPremi(unittest.TestCase):
    def test_premi_manche1_mese_per_mese(self):
        pm = lc.premi_modello(MANCHE_1)
        self.assertEqual(len(pm["veri"]), 11)  # gennaio-novembre saldati durante la partita
        for mm, vero in pm["veri"].items():
            self.assertLess(abs(pm["stima"][mm] - vero) / vero, 0.025, f"mese {mm + 1}")
        tot_v, tot_s = sum(pm["veri"].values()), sum(pm["stima"][m] for m in pm["veri"])
        self.assertLess(abs(tot_s - tot_v) / tot_v, 0.01)

    def test_premi_totali_altre_partite(self):
        for cart in _partite():
            pm = lc.premi_modello(cart)
            tot_v = sum(pm["veri"].values())
            if tot_v < 1000:
                continue  # strategia vecchia: quasi nessun premio
            with self.subTest(partita=cart.name):
                tot_s = sum(pm["stima"][m] for m in pm["veri"])
                self.assertLess(abs(tot_s - tot_v) / tot_v, 0.02)

    def test_incentivo_mensile_dal_cumulato(self):
        inc = lc.incentivo_per_mese(lc.partita(MANCHE_1))
        for mm, vero in inc["veri"].items():
            if vero > 1000:
                self.assertLess(abs(inc["stima"][mm] - vero) / vero, 0.10, f"mese {mm + 1}")


class Simulazione(unittest.TestCase):
    def test_decisioni_giocate_riproducono_la_cassa(self):
        cfg = config.Config()
        for cart in _partite():
            with self.subTest(partita=cart.name):
                P = lc.partita(cart)
                sim = lc.simula(P, None, cfg)
                vere = [P.turni[t].cassa / 100 for t in P.ticks]
                for a, b in zip(sim["cassa_eur"], vere):
                    self.assertAlmostEqual(a, b, places=2)
                soc_vero = sum(-P.turni[t].movimenti.get("sociale", 0) / 100 for t in P.ticks)
                self.assertAlmostEqual(sim["sociale_pagato_eur"], soc_vero, places=1)
                premi_veri = sum(-P.turni[t].movimenti.get("premio", 0) / 100 for t in P.ticks)
                self.assertAlmostEqual(sim["premi_pagati_eur"], premi_veri, places=1)  # saldi registrati
                self.assertAlmostEqual(sim["premi_totali_stimati_eur"],
                                       premi_veri + sum(s["premi"] for s in sim["saldi_stimati"]), places=1)

    def test_listino_piu_caro_costa_di_piu(self):
        P = lc.partita(MANCHE_1)
        alt = {}
        for t, d in P.decisioni_giocate.items():
            d2 = {**d, "listino": {c: {k: [x * 1.2 for x in v] for k, v in d["listino"][c].items()}
                                   for c in d["listino"]}}
            alt[t] = d2
        base, caro = lc.simula(P, None, config.Config()), lc.simula(P, alt, config.Config())
        self.assertGreater(caro["premi_pagati_eur"], base["premi_pagati_eur"] * 1.15)
        self.assertLess(caro["cassa_fine_anno_eur"], base["cassa_fine_anno_eur"])

    def test_ciclo_chiuso_spento_manche1(self):
        """A interruttori spenti il ciclo chiuso rifà le 25 decisioni giocate e la cassa vera."""
        r = lc.ciclo_chiuso(MANCHE_1, config.Config())
        self.assertEqual(r["uguali_alle_giocate"], 25)
        ind = r["indicatori"]
        self.assertAlmostEqual(ind["cassa_minima_eur"], 575.29, places=2)
        self.assertFalse(ind["sotto_pavimento"])
        self.assertGreater(ind["cassa_fine_anno_eur"], 0)


if __name__ == "__main__":
    unittest.main()
