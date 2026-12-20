"""Campana (energia condivisa ora per ora fino a fine partita) e greedy sul guadagno marginale. Nessuna rete."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cer.campana import Campana, orario, scegli_greedy  # noqa: E402

SOLE = [0.0] * 8 + [10.0] * 8 + [0.0] * 8      # immissione di giorno
CONSUMO = [2.0] * 24


class Valore(unittest.TestCase):
    def test_stagioni(self):
        inverno = Campana(SOLE, CONSUMO, [(30, 0.1)])
        estate = Campana(SOLE, CONSUMO, [(30, 1.0)])
        giorno = [0.0] * 8 + [1.0] * 8 + [0.0] * 8
        zero = [0.0] * 24
        # un consumatore di giorno vale d'estate (immissione in eccesso), poco d'inverno
        self.assertGreater(estate.delta(zero, giorno), inverno.delta(zero, giorno))
        # un produttore vale d'inverno (prelievo scoperto), nulla d'estate
        self.assertGreater(inverno.delta(giorno, zero), estate.delta(giorno, zero))
        self.assertAlmostEqual(estate.delta(giorno, zero), 0.0)

    def test_concava_e_greedy(self):
        c = Campana(SOLE, CONSUMO, [(30, 1.0)])
        giorno = [0.0] * 8 + [4.0] * 8 + [0.0] * 8
        zero = [0.0] * 24
        primo = c.delta(zero, giorno)
        c2 = c.copia()
        c2.aggiungi(zero, giorno)
        self.assertLessEqual(c2.delta(zero, giorno), primo)   # il secondo consumatore vale meno del primo
        voci = {f"p{i}": {"di": zero, "dp": giorno, "p": 1.0, "costo": 10.0, "peso": 1.0} for i in range(5)}
        scelti = scegli_greedy(c, voci, budget=1000, max_n=5)
        self.assertEqual(len(scelti), 2)   # dopo due consumatori l'immissione di giorno è finita
        self.assertEqual(len(scegli_greedy(c, voci, budget=15, max_n=5)), 1)

    def test_orario(self):
        h = orario([4.0, 0, 0, 0, 0, 8.0], giorni=1)
        self.assertEqual(len(h), 24)
        self.assertAlmostEqual(sum(h), 12.0)


if __name__ == "__main__":
    unittest.main()
