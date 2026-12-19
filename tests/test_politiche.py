"""Politiche componibili della strategia (cer/strategia/politiche.py). Nessuna rete.
Avvio: .venv/bin/python -m unittest tests.test_politiche -v"""
import dataclasses
import random
import sys
import unittest
from pathlib import Path

RADICE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RADICE))
sys.path.insert(1, str(RADICE / "tests" / "harness"))

import prova_locale  # noqa: E402
from cer import config, contesto, strategia  # noqa: E402
from cer.sociale.minimo import sociale_minimo  # noqa: E402
from cer.strategia import politiche  # noqa: E402
from fixtures import osservazione  # noqa: E402

MANCHE_1 = RADICE / "registrazioni" / "m261219-89cb5b"
CAMPI = [f.name for f in dataclasses.fields(politiche.Politiche) if f.name != "nome"]


def tutto_acceso() -> config.Config:
    return config.Config(**{f.name: True for f in dataclasses.fields(config.Config) if f.name.startswith("USA_") and f.name != "USA_CONDIVISIONE"})


class Composizione(unittest.TestCase):
    def test_spento_uguale_manche_1(self):
        p = politiche.politiche_da_config(config.Config())
        for c in CAMPI:
            self.assertIs(getattr(p, c), getattr(politiche.MANCHE_1, c), c)

    def test_acceso_usa_le_politiche_della_manche_2(self):
        p = politiche.politiche_da_config(tutto_acceso())
        self.assertIs(p.stabilita_listino, politiche.listino_tenuta_e_limiti)
        self.assertIs(p.tetto_premi, politiche.tetto_premi_su_acconto)
        self.assertIs(p.sociale, politiche.sociale_puntuale)
        self.assertIs(p.budget_offerte, politiche.budget_a_impegni)
        self.assertIs(p.offerte, politiche.offerte_sul_valore)
        self.assertIs(p.campagne, politiche.campagne_in_sonda)

    def test_politiche_dal_contesto(self):
        """Una politica passata in ctx["politiche"] sostituisce quella degli interruttori, il resto non cambia."""
        obs = osservazione(3, 10, random.Random(1))
        ctx = contesto.prepara(obs, None, config.Config())
        base = strategia.decide(obs, None, ctx)
        fisso = round(sociale_minimo(obs) + 1.0, 2)
        mia = dataclasses.replace(politiche.MANCHE_1, sociale=lambda o, a, par, c: fisso, nome="prova")
        d = strategia.decide(obs, None, {**ctx, "politiche": mia})
        self.assertEqual(d["sociale_eur"], fisso)
        self.assertEqual(d["listino"], base["listino"])


@unittest.skipUnless((MANCHE_1 / "tick_000.json").exists(), "registrazione della manche 1 assente")
class ReplayConPolitiche(unittest.TestCase):
    def test_manche_1_con_politiche_esplicite_25_su_25(self):
        """MANCHE_1 passata nel contesto rigioca la manche 1 identica (come con gli interruttori spenti)."""
        def ctx_fn(obs, ms):
            return {**contesto.prepara(obs, ms, config.Config()), "politiche": politiche.MANCHE_1}
        r = prova_locale.replay_fedele(MANCHE_1, spento=True, verboso=False, ctx_fn=ctx_fn)
        self.assertEqual(r["uguali"], r["totale"], r["differenze"])
        self.assertEqual(r["totale"], 25)


if __name__ == "__main__":
    unittest.main()
