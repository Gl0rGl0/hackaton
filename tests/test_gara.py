"""Test offline della gara Gemini con ragionamento adattivo: nessuna rete, _una è finta.
Avvio: .venv/bin/python -m unittest discover -s tests -v"""
import asyncio
import os
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from cer.gemini import gara  # noqa: E402

LITE = gara.Candidato("lite", False, "gemini-3.5-flash-lite", "x")
FLASH = gara.Candidato("flash", True, "gemini-3.5-flash", "x")
IGNOTO = gara.Candidato("ignoto", False, "modello-nuovo", "x")
TAB = {"gemini-3.5-flash-lite": {"low": 1, "medium": 3, "high": 6},
       "gemini-3.5-flash": {"low": 2, "medium": 5, "high": 10}}
ENV = {"GEMINI_LIVELLO_ADATTIVO": "1", "GEMINI_FINESTRA_S": "60", "GEMINI_RISERVA_N": "1",
       "GEMINI_LIVELLO_MAX": "high", "GEMINI_LATENZE": ""}


def finta(tempi: dict, falliti=()):
    """_una finta: dorme tempi[(nome, livello)] secondi, fallisce per le coppie in falliti."""
    async def _una(c, testo, add_usage, livello=None, compito=None):
        await asyncio.sleep(tempi.get((c.nome, livello), 0.01))
        if (c.nome, livello) in falliti:
            raise RuntimeError("503")
        return {"aggressivita": 0.5, "_fonte": f"{c.nome}/{livello}"}
    return _una


class SceltaLivello(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, ENV)
        self.env.start()
        self.tab = mock.patch.object(gara, "LATENZE_P90", TAB)
        self.tab.start()

    def tearDown(self):
        self.env.stop()
        self.tab.stop()

    def test_finestra_larga_sceglie_high(self):
        self.assertEqual(gara.scegli_livello("gemini-3.5-flash-lite", 25), "high")
        self.assertEqual(gara.scegli_livello("gemini-3.5-flash", 25), "high")

    def test_finestra_media_sceglie_medium(self):
        self.assertEqual(gara.scegli_livello("gemini-3.5-flash-lite", 4), "medium")
        self.assertEqual(gara.scegli_livello("gemini-3.5-flash", 7), "medium")

    def test_finestra_stretta_resta_base(self):
        self.assertEqual(gara.scegli_livello("gemini-3.5-flash", 3), "low")
        self.assertEqual(gara.scegli_livello("gemini-3.5-flash-lite", 0.5), "low")

    def test_modello_ignoto_resta_base(self):
        self.assertEqual(gara.scegli_livello("modello-nuovo", 100), "low")

    def test_interruttore_spento(self):
        with mock.patch.dict(os.environ, {"GEMINI_LIVELLO_ADATTIVO": "0"}):
            self.assertEqual(gara.scegli_livello("gemini-3.5-flash-lite", 100), "low")
            self.assertEqual(gara.piano([LITE, FLASH], 100), [(LITE, "low"), (FLASH, "low")])

    def test_livello_massimo(self):
        with mock.patch.dict(os.environ, {"GEMINI_LIVELLO_MAX": "medium"}):
            self.assertEqual(gara.scegli_livello("gemini-3.5-flash-lite", 100), "medium")

    def test_latenze_da_env(self):
        with mock.patch.dict(os.environ, {"GEMINI_LATENZE": '{"modello-nuovo": {"medium": 2}}'}):
            self.assertEqual(gara.scegli_livello("modello-nuovo", 5), "medium")
        with mock.patch.dict(os.environ, {"GEMINI_LATENZE": "non json"}):
            self.assertEqual(gara.scegli_livello("gemini-3.5-flash-lite", 25), "high")

    def test_piano_con_riserva_sul_piu_veloce(self):
        p = gara.piano([FLASH, LITE, IGNOTO], 25)
        self.assertEqual(p, [(FLASH, "high"), (LITE, "high"), (IGNOTO, "low"), (LITE, "low")])


class Gara(unittest.TestCase):
    def setUp(self):
        self.env = mock.patch.dict(os.environ, ENV)
        self.env.start()
        self.tab = mock.patch.object(gara, "LATENZE_P90", TAB)
        self.tab.start()

    def tearDown(self):
        self.env.stop()
        self.tab.stop()

    def corri(self, tempi, timeout, falliti=(), lista=(LITE, FLASH)):
        with mock.patch.object(gara, "_una", finta(tempi, falliti)):
            t0 = time.monotonic()
            p = asyncio.run(gara.proponi_gara("{}", timeout, None, list(lista)))
            return p, time.monotonic() - t0

    def test_aspetta_il_livello_alto(self):
        # la riserva low arriva subito, ma si aspetta la risposta high entro la finestra
        p, dt = self.corri({("lite", "low"): 0.01, ("lite", "high"): 0.2, ("flash", "high"): 0.3}, 25)
        self.assertTrue(p["_fonte"].endswith("/high"))
        self.assertLess(dt, 0.28)  # torna alla prima high, non aspetta anche flash

    def test_ricaduta_su_low_a_fine_finestra(self):
        # lite sale a high (p90 0,2 s nella finestra di 0,3 s) ma non arriva in tempo: vince la riserva low
        with mock.patch.dict(os.environ, {"GEMINI_FINESTRA_S": "0.3"}), \
                mock.patch.object(gara, "LATENZE_P90", {"gemini-3.5-flash-lite": {"low": 0.1, "high": 0.2}}):
            p, dt = self.corri({("lite", "low"): 0.01, ("lite", "high"): 5, ("flash", "low"): 5}, 25)
        self.assertEqual(p["_fonte"], "lite/low")
        self.assertLess(dt, 0.6)

    def test_ricaduta_se_gli_alti_falliscono(self):
        p, dt = self.corri({("lite", "low"): 0.05, ("lite", "high"): 0.01, ("flash", "high"): 0.02}, 25,
                           falliti={("lite", "high"), ("flash", "high")})
        self.assertEqual(p["_fonte"], "lite/low")
        self.assertLess(dt, 0.3)

    def test_spento_vince_il_primo(self):
        with mock.patch.dict(os.environ, {"GEMINI_LIVELLO_ADATTIVO": "0"}):
            p, dt = self.corri({("lite", "low"): 0.01, ("flash", "low"): 0.5}, 25)
        self.assertEqual(p["_fonte"], "lite/low")
        self.assertLess(dt, 0.3)

    def test_nessuna_risposta_timeout(self):
        with mock.patch.dict(os.environ, {"GEMINI_FINESTRA_S": "0.2"}):
            with self.assertRaises(asyncio.TimeoutError):
                self.corri({("lite", "low"): 5, ("flash", "low"): 5}, 25)

    def test_tutti_falliti(self):
        with mock.patch.dict(os.environ, {"GEMINI_LIVELLO_ADATTIVO": "0"}):
            with self.assertRaises(RuntimeError):
                self.corri({}, 25, falliti={("lite", "low"), ("flash", "low")})


if __name__ == "__main__":
    unittest.main()


class Cascata(unittest.TestCase):
    """Catena di ripiego: gara fallita o scaduta → modello più veloce → errore (decide il codice)."""

    def setUp(self):
        self.env = mock.patch.dict(os.environ, {**ENV, "GEMINI_QUOTA_PRIMO": "0.5", "GEMINI_RIPIEGO_MIN_S": "0.2"})
        self.env.start()
        self.tab = mock.patch.object(gara, "LATENZE_P90", TAB)
        self.tab.start()
        from cer.gemini import consulta
        self.consulta = consulta

    def tearDown(self):
        self.env.stop()
        self.tab.stop()

    def _corri(self, tempi, falliti, timeout=2.0):
        with mock.patch.object(gara, "_una", finta(tempi, falliti)), \
                mock.patch.object(gara, "candidati", lambda: [LITE, FLASH]):
            return asyncio.run(self.consulta.a_cascata("{}", timeout, None))

    def test_gara_ok(self):
        p = self._corri({}, ())
        self.assertNotIn("ripiego", p["_fonte"])

    def test_errori_poi_ripiego(self):
        # nella gara falliscono tutte le chiamate; il ripiego al livello base risponde
        calls = {"n": 0}
        base = finta({}, ())

        async def una(c, testo, add_usage, livello=None, compito=None):
            calls["n"] += 1
            if calls["n"] <= 3:          # le chiamate della gara
                raise RuntimeError("503")
            return await base(c, testo, add_usage, livello)
        with mock.patch.object(gara, "_una", una), mock.patch.object(gara, "candidati", lambda: [LITE, FLASH]):
            p = asyncio.run(self.consulta.a_cascata("{}", 2.0, None))
        self.assertIn("ripiego", p["_fonte"])

    def test_lenti_poi_ripiego_veloce(self):
        tempi = {("lite", "high"): 5, ("flash", "high"): 5, ("lite", "low"): 5, ("flash", "low"): 5}
        with self.assertRaises(Exception):
            self._corri(tempi, (), timeout=1.0)   # nessuno risponde nemmeno nel ripiego: decide il codice

    def test_tutti_falliti_solleva(self):
        falliti = {(n, lv) for n in ("lite", "flash") for lv in gara.LIVELLI}
        with self.assertRaises(Exception):
            self._corri({}, falliti)
