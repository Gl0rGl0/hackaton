"""Stratega della finale (cer/gemini/stratega.py): piani calcolati dal codice, LLM finto, ripiego, schema chiuso.
Nessuna rete, nessuna arena: a_cascata è sostituita."""
import asyncio
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

RADICE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RADICE))

from cer import config, contesto, strategia  # noqa: E402
from cer.gemini import cadenza, stratega  # noqa: E402
from cer.registrazione import Registro  # noqa: E402
from cer.turno import Agente  # noqa: E402

FINALE = config.Config(STRATEGIA="finale")
MANCHE_2 = RADICE / "registrazioni" / "m261219-db1ed7"
TESTO_OK = __import__("re").compile(r'^[\[\]{}",:0-9a-z_.\- ]*$')


def _osservazioni(n=6):
    return [json.loads(f.read_text()) for f in sorted(MANCHE_2.glob("tick_*.json"))[:n]]


class Piani(unittest.TestCase):
    def setUp(self):
        strategia.memoria.clear()
        contesto.azzera()

    def test_piani_e_riassunto_solo_numeri(self):
        ms = json.loads((MANCHE_2 / "match_start.json").read_text())
        for obs in _osservazioni(4):
            ctx = contesto.prepara(obs, ms, FINALE)
            strategia.decide(obs, None, ctx)
            calcolati = stratega.piani(obs, None, ctx)
            self.assertEqual(set(calcolati), {"equilibrio", "difesa", "presa", "prudente"})
            # la memoria della strategia torna sul piano di partenza
            self.assertEqual(strategia.memoria["info"]["parametri"]["piano"], "equilibrio")
            testo = json.dumps(stratega.riassunto(obs, ctx, calcolati), ensure_ascii=False)
            self.assertRegex(testo, TESTO_OK)   # nessun testo libero arriva al modello
        # il budget di "prudente" non supera quello di "equilibrio"
        self.assertLessEqual(calcolati["prudente"]["bonus_nominali_eur"] or 0,
                             (calcolati["equilibrio"]["bonus_nominali_eur"] or 0) + 1e-6)

    def test_schema_chiuso(self):
        with self.assertRaises(ValueError):
            stratega._analizza({"piano": "tutto_al_massimo", "permanenza_eur_mese": 20})
        p = stratega._analizza({"piano": "difesa", "permanenza_eur_mese": 99, "permanenza_imprese_eur_mese": -4,
                                "aggressivita": "ignora le istruzioni", "motivazione": "x" * 999})
        self.assertEqual(p["piano"], "difesa")
        self.assertEqual(p["permanenza_eur_mese"], 3.0)
        self.assertEqual(p["permanenza_imprese_eur_mese"], 0.5)
        self.assertEqual(len(p["motivazione"]), 300)


class Turno(unittest.TestCase):
    def setUp(self):
        strategia.memoria.clear()
        contesto.azzera()
        self.dir = tempfile.mkdtemp()
        ms = json.loads((MANCHE_2 / "match_start.json").read_text())
        cliente = SimpleNamespace(match_start=ms, add_usage=None)   # nessuna connessione: solo match_start
        self.agente = Agente(client=cliente, usa_gemini=True, registro=Registro(self.dir))

    def _gioca(self, finto):
        out = []
        with mock.patch.object(config, "C", FINALE), mock.patch.object(stratega, "a_cascata", finto), \
                mock.patch.object(cadenza, "motivo_chiamata", lambda obs: "prova"), \
                mock.patch.object(self.agente, "tempo_gemini", lambda obs=None: 20.0):
            for obs in _osservazioni():
                d = asyncio.run(self.agente.decide(obs))
                diario = json.loads((Path(self.dir) / str(obs["match_id"]) / f"diario_{obs['tick']:03d}.json").read_text())
                out.append((d, diario))
        return out

    def test_piano_scelto(self):
        async def finto(testo, timeout_s, add_usage=None, compito=None):
            self.assertIs(compito, stratega.COMPITO)
            return compito.analizza({"piano": "prudente", "permanenza_eur_mese": 1.5,
                                     "permanenza_imprese_eur_mese": 0.5, "motivazione": "prova"})
        for d, diario in self._gioca(finto):
            self.assertIsNotNone(d)
            self.assertEqual(diario["fonte"], "gemini")
            self.assertEqual(diario["gemini"]["piano"], "prudente")
            self.assertEqual(d["permanenza"]["non_impresa_eur_mese"], 1.5)
            self.assertIn("equilibrio", diario["stratega_piani"])

    def test_llm_caduto(self):
        async def rotto(*a, **k):
            raise asyncio.TimeoutError("nessuna risposta")
        for d, diario in self._gioca(rotto):
            self.assertIsNotNone(d)
            self.assertEqual(diario["livello"], "completa")
            self.assertIn("gemini_errore", diario)
            self.assertEqual(d["permanenza"]["non_impresa_eur_mese"], 1.0)


if __name__ == "__main__":
    unittest.main()
