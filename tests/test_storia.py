"""Test offline del pacchetto E (storia.py) sulla manche 1 registrata. Nessuna rete, nessuna scrittura dentro
registrazioni/: la storia si salva in una cartella temporanea.
Avvio: .venv/bin/python -m unittest tests.test_storia -v"""
import json
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

RADICE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RADICE))
sys.path.insert(1, str(RADICE / "tests" / "harness"))

from cer import config  # noqa: E402
from cer.osservazione import storia  # noqa: E402

MANCHE1 = RADICE / "registrazioni" / "m261219-89cb5b"
ACCESA = config.Config(USA_STORIA=True)


def _json(f: Path):
    return json.loads(f.read_text())


@unittest.skipUnless((MANCHE1 / "tick_000.json").exists(), "registrazioni della manche 1 assenti")
class ManchUno(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp(prefix="test_storia_"))
        cls.ms = _json(MANCHE1 / "match_start.json")
        cls.n = len(list(MANCHE1.glob("tick_*.json")))
        cls.obs = [_json(MANCHE1 / f"tick_{t:03d}.json") for t in range(cls.n)]
        cls.dec = [_json(MANCHE1 / f"decisione_{t:03d}.json") for t in range(cls.n)]
        cls.patch = mock.patch.object(storia, "CARTELLA_BASE", cls.tmp / "base")  # mai in registrazioni/
        cls.patch.start()
        cls.stato = {"E_cartella": str(cls.tmp / "vivo")}
        cls.ctx_turno, cls.tempi, cls.istantanee = [], [], {}
        for t in range(cls.n):
            ctx = {"cfg": ACCESA, "match_start": cls.ms, "stato": cls.stato}
            t0 = time.perf_counter()
            storia.aggiorna(cls.obs[t], ctx)
            cls.tempi.append(time.perf_counter() - t0)
            if t in (2, 13):
                cls.istantanee[f"{t}a"] = json.loads(json.dumps(cls.stato["E_storia"].to_dict()))
            storia.registra_decisione(cls.obs[t], cls.dec[t], ctx)
            cls.ctx_turno.append(ctx)
            if t == 12:
                cls.istantanee[12] = json.loads(json.dumps(cls.stato["E_storia"].to_dict()))

    @classmethod
    def tearDownClass(cls):
        cls.patch.stop()
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def test_nessun_errore(self):
        for t, ctx in enumerate(self.ctx_turno):
            self.assertFalse(ctx.get("errori"), f"turno {t}: {ctx.get('errori')}")

    def test_apertura_al_turno_2(self):
        for t in (0, 1):
            self.assertFalse(self.ctx_turno[t]["apertura"]["aperto"])
            self.assertEqual(self.ctx_turno[t]["fase"], "preparazione")
        ap = self.ctx_turno[2]["apertura"]
        self.assertTrue(ap["aperto"])
        self.assertEqual(ap["turno_apertura"], 2)
        self.assertEqual(ap["data"], "2027-01-31")
        self.assertEqual(self.ctx_turno[2]["fase"], "presa")
        self.assertEqual(self.ctx_turno[3]["fase"], "presa")
        self.assertNotIn(self.ctx_turno[4]["fase"], ("preparazione", "presa"))
        n_fin = max(2, round(ACCESA.TURNI_FINALI_FRAZIONE * self.n))
        for t in range(self.n - n_fin, self.n):
            self.assertEqual(self.ctx_turno[t]["fase"], "finale")
        self.assertEqual(self.ctx_turno[self.n - n_fin - 1]["fase"] != "finale", True)

    def test_senza_storia(self):
        ctx = {"cfg": config.Config(), "match_start": self.ms}
        aperti = [storia.mercato_aperto(o, ctx) for o in self.obs]
        self.assertEqual(aperti.index(True), 2)
        self.assertTrue(all(aperti[2:]))
        self.assertEqual(storia.fase_da_calendario(self.obs[0], ctx), "preparazione")
        self.assertIsNone(storia.fase_da_calendario(self.obs[10], ctx))
        self.assertEqual(storia.fase_da_calendario(self.obs[-1], ctx), "finale")
        # anche senza match_start (data del vincolo da since dei membri)
        self.assertFalse(storia.mercato_aperto(self.obs[1], {"cfg": config.Config()}))

    def test_registro_industrie_turno_2(self):
        reg = self.istantanee["2a"]["registro"]
        visti_t2 = [c["id"] for c in self.obs[2]["market"]["candidates"] if c["type"] == "piccola_industria"]
        self.assertEqual(len(visti_t2), 17)
        for pid in visti_t2:
            r = reg[pid]
            self.assertEqual(r["tipo"], "piccola_industria")
            self.assertEqual(r["libero_dal"], "2027-01-31")
            self.assertIsNotNone(r["cer"])
        # i nostri membri hanno libero_dal = since + vincolo
        nostri = [r for r in reg.values() if r["nostro"]]
        self.assertEqual(len(nostri), len(self.obs[2]["cer"]["members"]))
        # offerte registrate con esito al turno dopo
        reg_fine = self.stato["E_storia"].registro
        esiti = [o["esito"] for r in reg_fine.values() for o in r["offerte"]]
        self.assertGreater(esiti.count("accettata"), 100)
        self.assertGreater(esiti.count("rifiutata"), 100)
        self.assertLessEqual(esiti.count("in_corso"), len(self.dec[-1]["offerte"]))

    def test_cer_in_difficolta_entro_turno_5(self):
        viste = set()
        for t in range(6):
            viste |= set(self.ctx_turno[t]["segnali"]["avversari"]["in_difficolta"])
        self.assertIn("cer_00", viste)
        self.assertIn("cer_01", viste)

    def test_segnali_ben_formati(self):
        for t, ctx in enumerate(self.ctx_turno):
            s = ctx["segnali"]
            for k in ("S1", "S2", "S3", "S4", "S5"):
                self.assertIn("allarme", s[k])
                self.assertIn("attivo", s[k])
            self.assertIsInstance(s["piano_b"], list)
            if not ctx["apertura"]["aperto"]:
                self.assertEqual(s["piano_b"], [])
            av = s["avversari"]
            for k in ("miglior_valore_per_tipo", "ci_prendono", "prendiamo_da", "reputazione", "in_difficolta"):
                self.assertIn(k, av)

    def test_tempi_e_memoria(self):
        self.assertLess(max(self.tempi), 0.2)
        dim = len(json.dumps(self.stato["E_storia"].to_dict()))
        self.assertLess(dim, 5_000_000)

    def test_ricostruzione_dai_file(self):
        rif = self.istantanee[12]
        st = storia.ricostruisci(MANCHE1, fino_a=13, cfg=ACCESA)
        self.assertEqual(json.loads(json.dumps(st.to_dict())), rif)

    def test_riavvio_da_storia_json(self):
        """Processo che riparte al turno 13: storia.json (scritto al turno 12) + file dei turni."""
        cart = self.tmp / "riavvio" / self.ms["match_id"]
        cart.mkdir(parents=True)
        stato = {"E_cartella": str(self.tmp / "riavvio")}
        for t in range(13):
            ctx = {"cfg": ACCESA, "match_start": self.ms, "stato": stato}
            storia.aggiorna(self.obs[t], ctx)
            storia.registra_decisione(self.obs[t], self.dec[t], ctx)
        self.assertTrue((cart / "storia.json").exists())
        nuovo = {"E_cartella": str(self.tmp / "riavvio")}
        for t in range(13, self.n):
            ctx = {"cfg": ACCESA, "match_start": self.ms, "stato": nuovo}
            storia.aggiorna(self.obs[t], ctx)
            storia.registra_decisione(self.obs[t], self.dec[t], ctx)
        self.assertEqual(json.loads(json.dumps(nuovo["E_storia"].to_dict())),
                         json.loads(json.dumps(self.stato["E_storia"].to_dict())))
        self.assertEqual(ctx["segnali"], self.ctx_turno[-1]["segnali"])

    def test_riavvio_senza_storia_json(self):
        """Riavvio senza storia.json: si ricostruisce dai tick/decisioni in una copia della partita."""
        cart = self.tmp / "copia" / self.ms["match_id"]
        cart.mkdir(parents=True)
        for t in range(13):
            for nome in (f"tick_{t:03d}.json", f"decisione_{t:03d}.json"):
                shutil.copy(MANCHE1 / nome, cart / nome)
        shutil.copy(MANCHE1 / "match_start.json", cart / "match_start.json")
        stato = {"E_cartella": str(self.tmp / "copia")}
        ctx = {"cfg": ACCESA, "match_start": self.ms, "stato": stato}
        storia.aggiorna(self.obs[13], ctx)
        self.assertEqual(json.loads(json.dumps(stato["E_storia"].to_dict())), self.istantanee["13a"])
        self.assertEqual(ctx["segnali"]["piano_b"], self.ctx_turno[13]["segnali"]["piano_b"])

    def test_spenta_non_fa_nulla(self):
        ctx = {"cfg": config.Config(), "match_start": self.ms, "stato": {}}
        storia.aggiorna(self.obs[2], ctx)
        storia.registra_decisione(self.obs[2], self.dec[2], ctx)
        self.assertEqual(set(ctx), {"cfg", "match_start", "stato"})
        self.assertEqual(ctx["stato"], {})


class Robustezza(unittest.TestCase):
    def test_osservazioni_sporche(self):
        from fixtures import scenari
        tmp = Path(tempfile.mkdtemp(prefix="test_storia_sporco_"))
        try:
            stato = {"E_cartella": str(tmp)}
            for obs in scenari() + [{}, None, "x", {"cer": None, "market": "x", "tick": "a"}]:
                ctx = {"cfg": ACCESA, "match_start": None, "stato": stato}
                storia.aggiorna(obs, ctx)
                storia.registra_decisione(obs, {"offerte": [{"candidate_id": "p0001", "bonus_eur": "x"}, None]}, ctx)
                self.assertFalse(ctx.get("errori"), ctx.get("errori"))
                storia.mercato_aperto(obs, ctx)
                storia.fase_da_calendario(obs, ctx)
                storia.registro(ctx)
            for x in (None, 5, "x"):
                storia.aggiorna({}, x)
                storia.registra_decisione({}, {}, x)
                storia.registro(x)
                storia.mercato_aperto(x, x)
                storia.fase_da_calendario(x, x)
            storia.ricostruisci(tmp / "non_esiste")
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


@unittest.skipUnless((MANCHE1 / "tick_000.json").exists(), "registrazioni della manche 1 assenti")
class DecisioneInvariata(unittest.TestCase):
    def test_storia_accesa_da_sola_non_cambia_la_decisione(self):
        """Con USA_STORIA spento il replay è quello del tag; con la sola storia accesa (nessun consumatore)
        la decisione non cambia. CARTELLA_BASE è spostata: nessuna scrittura in registrazioni/."""
        from cer import contesto
        import prova_locale
        tmp = Path(tempfile.mkdtemp(prefix="test_storia_replay_"))
        try:
            with mock.patch.object(storia, "CARTELLA_BASE", tmp):
                spento = prova_locale.replay_fedele(MANCHE1, spento=True, verboso=False)
                self.assertEqual(spento["uguali"], spento["totale"])
                acceso = prova_locale.replay_fedele(
                    MANCHE1, verboso=False, ctx_fn=lambda o, ms: contesto.prepara(o, ms, ACCESA))
                self.assertEqual(acceso["uguali"], acceso["totale"])
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    unittest.main()
