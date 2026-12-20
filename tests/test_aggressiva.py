"""Strategia aggressiva (STRATEGIA=aggressiva, branch what-if): configurazione, politiche, partite intere offline.
Nessuna rete, nessuna arena."""
import json
import os
import sys
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

RADICE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RADICE))

from cer import config, contesto, sicurezza, strategia  # noqa: E402
from cer.cassa import fido  # noqa: E402
from cer.strategia import politiche  # noqa: E402

AGGRESSIVA = config.aggressiva()
FINALE_PARTITA = RADICE / "registrazioni" / "m261220-daae3b"
MANCHE_1 = RADICE / "registrazioni" / "m261219-89cb5b"


class Configurazione(unittest.TestCase):
    def test_preset_e_politiche(self):
        self.assertTrue(AGGRESSIVA.finale)
        self.assertTrue(AGGRESSIVA.aggressiva)
        self.assertFalse(config.Config(STRATEGIA="finale").aggressiva)
        self.assertEqual(politiche.politiche_da_config(AGGRESSIVA).nome, "aggressiva")
        self.assertEqual(politiche.politiche_da_config(config.Config(STRATEGIA="finale")).nome, "finale")

    def test_preset_dal_env(self):
        with mock.patch.dict(os.environ, {"STRATEGIA": "aggressiva", "USA_CRISI": "1"}, clear=False):
            os.environ.pop("FIDO_PAVIMENTI", None)
            cfg = config.carica()
        self.assertEqual(cfg.FIDO_PAVIMENTI, config.PRESET_AGGRESSIVA["FIDO_PAVIMENTI"])
        self.assertFalse(cfg.USA_CRISI)
        with mock.patch.dict(os.environ, {"STRATEGIA": "aggressiva", "FIDO_PAVIMENTI": "03-31:-1000"}, clear=False):
            self.assertEqual(config.carica().FIDO_PAVIMENTI, "03-31:-1000")

    def test_pavimenti(self):
        ctx = {"cfg": AGGRESSIVA}
        self.assertEqual(fido.pavimento(ctx, date(2027, 2, 1)), -4500.0)
        self.assertEqual(fido.pavimento(ctx, date(2027, 7, 1)), -3500.0)
        self.assertEqual(fido.pavimento(ctx, date(2027, 12, 1)), 0.0)


class Partita(unittest.TestCase):
    def _gioca(self, cartella):
        strategia.memoria.clear()
        contesto.azzera()
        ms = json.loads((cartella / "match_start.json").read_text())
        out = []
        for f in sorted(cartella.glob("tick_*.json")):
            obs = json.loads(f.read_text())
            ctx = contesto.prepara(obs, ms, AGGRESSIVA)
            decisione = strategia.decide(obs, None, ctx)
            info = json.loads(json.dumps(strategia.memoria.get("info") or {}, default=str))
            note: list = []
            valida = sicurezza.valida(decisione, obs, note, ctx)
            out.append((obs, ctx, decisione, valida, info))
        return out

    def test_finale_offerte_e_vincoli(self):
        aziende = 0
        for obs, ctx, decisione, valida, info in self._gioca(FINALE_PARTITA):
            limiti = obs["limits"]
            self.assertLessEqual(len(valida["offerte"]), limiti["max_offerte"])
            self.assertTrue(all(o["bonus_eur"] < limiti["bonus_max_eur"] for o in valida["offerte"]))
            self.assertEqual(info["offerte"].get("metodo"), "aggressiva", obs["tick"])
            fin = ctx.get("finale") or {}
            nominale = sum(o["bonus_eur"] for o in valida["offerte"] if o["bonus_eur"] > AGGRESSIVA.QUOTA_INGRESSO_EUR)
            self.assertLessEqual(nominale, fin.get("budget_peggiore", 0) + 1e-6, obs["tick"])
            for scelta in info["offerte"]["scelti"]:
                if scelta["rapporto"] is not None:
                    self.assertGreaterEqual(scelta["rapporto"], AGGRESSIVA.SOGLIA_VETO)
                aziende += not scelta["tipo"].startswith("famiglia")
            self.assertEqual(info["parametri"]["piano"], "presa")
        # la finale offriva alle aziende quasi solo nei turni 3-4: qui per tutta la partita
        self.assertGreater(aziende, 60)

    def test_manche1_senza_errori(self):
        partita = self._gioca(MANCHE_1)
        self.assertEqual(len(partita), 25)
        for obs, ctx, decisione, valida, info in partita:
            self.assertIn("listino", valida)
            self.assertGreaterEqual(valida["permanenza"]["non_impresa_eur_mese"], 1.0)


if __name__ == "__main__":
    unittest.main()
