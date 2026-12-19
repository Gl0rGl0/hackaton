"""Catena di ripiego di agente.decide (A6): nessuna rete, nessun ArenaClient; i punti di rottura sono finti.
Avvio: .venv/bin/python -m unittest discover -s tests -v"""
import asyncio
import json
import random
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

RADICE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RADICE))
sys.path.insert(1, str(RADICE / "tests" / "harness"))

import agente  # noqa: E402
from cer import comuni  # noqa: E402
from cer import contesto  # noqa: E402
from cer import sicurezza  # noqa: E402
from cer import strategia  # noqa: E402
from fixtures import osservazione  # noqa: E402
from validatore import valida as severo  # noqa: E402

M1 = RADICE / "registrazioni" / "m261219-89cb5b"


def _osservazioni():
    out = [osservazione(3, 10, random.Random(1)), osservazione(4, 10, random.Random(2), sporco=True)]
    if (M1 / "tick_005.json").exists():
        out.append(json.loads((M1 / "tick_005.json").read_text()))
    return out


class CatenaDiRipiego(unittest.TestCase):
    def setUp(self):
        self.dir = Path(tempfile.mkdtemp())
        self.p_reg = mock.patch.object(agente, "REGISTRAZIONI", self.dir)
        self.p_reg.start()
        self.p_cli = mock.patch.object(agente, "client", None)
        self.p_cli.start()
        mock.patch.object(agente, "USA_GEMINI", False).start()  # mai Gemini vero nei test (.env può accenderlo)
        strategia._memoria.clear()
        contesto.azzera()

    def tearDown(self):
        mock.patch.stopall()
        shutil.rmtree(self.dir, ignore_errors=True)

    def _gira(self, obs):
        d = asyncio.run(agente.decide(obs))
        tick = int(comuni.numero(obs.get("tick")))
        diario_f = self.dir / str(obs.get("match_id")) / f"diario_{tick:03d}.json"
        diario = json.loads(diario_f.read_text()) if diario_f.exists() else None
        return d, diario

    def _controlla(self, d, obs, diario, livello, punti=()):
        self.assertIsNotNone(d)
        self.assertEqual(severo(d, obs), [], d)
        self.assertEqual(diario["livello"], livello)
        self.assertIn("versione", diario)
        visti = {e["punto"] for e in diario.get("errori", [])}
        for p in punti:
            self.assertIn(p, visti, diario.get("errori"))
        json.dumps(diario, allow_nan=False)

    def test_senza_errori(self):
        for obs in _osservazioni():
            d, diario = self._gira(obs)
            self._controlla(d, obs, diario, "completa")
            self.assertNotIn("errori", diario)
            self.assertIn("info", diario)

    def test_contesto_rotto(self):
        with mock.patch.object(contesto, "prepara", side_effect=RuntimeError("contesto")):
            for obs in _osservazioni():
                d, diario = self._gira(obs)
                self._controlla(d, obs, diario, "completa", ["contesto"])

    def test_gemini_rotto(self):
        async def rotto(*a, **k):
            raise RuntimeError("gemini")
        with mock.patch.object(agente, "USA_GEMINI", True), mock.patch.object(agente, "con_gemini", rotto):
            for obs in _osservazioni():
                d, diario = self._gira(obs)
                self._controlla(d, obs, diario, "senza_gemini", ["gemini"])

    def test_gemini_malformato_poi_valida_rotta(self):
        """Gemini restituisce una decisione su cui valida solleva: si scende alla strategia senza Gemini."""
        vera = sicurezza.valida

        async def strano(obs, base, diario):
            diario["gemini"] = {"aggressivita": 0.5}
            return {"marcatore": True}

        def valida_finta(d, *a, **k):
            if isinstance(d, dict) and d.get("marcatore"):
                raise ValueError("decisione strana")
            return vera(d, *a, **k)
        with mock.patch.object(agente, "USA_GEMINI", True), mock.patch.object(agente, "con_gemini", strano), \
                mock.patch.object(sicurezza, "valida", valida_finta):
            for obs in _osservazioni():
                d, diario = self._gira(obs)
                self._controlla(d, obs, diario, "senza_gemini", ["valida"])
                self.assertNotIn("gemini", diario)  # il replay fedele non deve riapplicarla
                self.assertIn("gemini_scartato", diario)

    def test_strategia_rotta_col_contesto(self):
        vera = strategia.decide

        def decide_finta(obs, par=None, ctx=None):
            if ctx is not None:
                raise RuntimeError("modulo nuovo rotto")
            return vera(obs, par, ctx)
        with mock.patch.object(strategia, "decide", decide_finta):
            for obs in _osservazioni():
                d, diario = self._gira(obs)
                self._controlla(d, obs, diario, "senza_offerte", ["strategia"])
                self.assertEqual(d["offerte"], [])
                self.assertEqual(d["campagne"], [])

    def test_strategia_rotta_sempre(self):
        with mock.patch.object(strategia, "decide", side_effect=RuntimeError("strategia")):
            for obs in _osservazioni():
                d, diario = self._gira(obs)
                self._controlla(d, obs, diario, "riserva", ["strategia"])
                self.assertEqual(diario["fonte"], "riserva")
                self.assertNotIn("info", diario)

    def test_valida_rotta_una_volta(self):
        vera = sicurezza.valida
        chiamate = {"n": 0}

        def valida_finta(*a, **k):
            chiamate["n"] += 1
            if chiamate["n"] == 1:
                raise RuntimeError("valida")
            return vera(*a, **k)
        with mock.patch.object(sicurezza, "valida", valida_finta):
            obs = _osservazioni()[0]
            d, diario = self._gira(obs)
            self._controlla(d, obs, diario, "senza_offerte", ["valida"])

    def test_tutto_rotto_tranne_la_riserva(self):
        vera = sicurezza.valida

        def valida_finta(d, obs, note=None, ctx=None):
            if note is not None:  # le chiamate della catena passano sempre la lista delle note
                raise RuntimeError("valida")
            return vera(d, obs, note, ctx)
        with mock.patch.object(contesto, "prepara", side_effect=RuntimeError("c")), \
                mock.patch.object(sicurezza, "valida", valida_finta):
            for obs in _osservazioni():
                d, diario = self._gira(obs)
                self._controlla(d, obs, diario, "riserva", ["contesto", "valida"])

    def test_riserva_rotta(self):
        with mock.patch.object(strategia, "decide", side_effect=RuntimeError("s")), \
                mock.patch.object(sicurezza, "decisione_riserva", side_effect=RuntimeError("r")):
            obs = _osservazioni()[0]
            d, diario = self._gira(obs)
            self.assertIsNone(d)
            self.assertEqual({e["punto"] for e in diario["errori"]}, {"strategia", "riserva"})

    def test_dopo_decisione_rotta(self):
        with mock.patch.object(contesto, "dopo_decisione", side_effect=RuntimeError("storia")):
            obs = _osservazioni()[0]
            d, diario = self._gira(obs)
            self._controlla(d, obs, diario, "completa", ["dopo_decisione"])

    def test_osservazione_non_dict(self):
        d, _ = self._gira({"tick": "x"})
        self.assertIsNotNone(d)
        self.assertEqual(severo(d, {}), [])

    def test_eventi_salvati(self):
        agente.evento({"type": "match_start", "match_id": "mx", "limits": {}})
        agente.evento({"type": "ack", "tick": 4, "accepted": True, "late": False, "errors": []})
        agente.evento({"type": "match_end", "match_id": "mx"})
        agente.evento({"type": "ack", "tick": None})
        agente.evento("spazzatura")
        nomi = {p.name for p in (self.dir / "mx").iterdir()}
        self.assertTrue({"match_start.json", "ack_004.json", "match_end.json"} <= nomi, nomi)

    def test_riduci(self):
        x = agente._riduci({"a": float("nan"), "b": list(range(100)), "c": {1, 2}, "d": object(), "e": "x" * 500})
        json.dumps(x, allow_nan=False)
        self.assertIsNone(x["a"])
        self.assertEqual(len(x["b"]), 30)
        self.assertEqual(len(x["e"]), 200)


if __name__ == "__main__":
    unittest.main()
