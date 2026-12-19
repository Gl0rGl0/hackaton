"""Test offline del pacchetto C (prezzi.py, meteo.py) sul replay della manche 1. Nessuna rete, nessuna arena.
Avvio: .venv/bin/python -m unittest discover -s tests -v

Nel replay l'osservazione contiene il listino giocato allora: la variazione per voce si misura confrontando la
decisione con obs.cer.listino dello stesso turno."""
import json
import sys
import unittest
from pathlib import Path

RADICE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RADICE))

from cer.osservazione import analisi  # noqa: E402
from cer import config  # noqa: E402
from cer import contesto  # noqa: E402
from cer.osservazione import meteo  # noqa: E402
from cer.listino import prezzi  # noqa: E402
import prova_locale  # noqa: E402
from cer import strategia  # noqa: E402

MANCHE1 = RADICE / "registrazioni" / "m261219-89cb5b"
CFG = config.Config(USA_APERTURA=True, USA_METEO=True)


def _listino(v=0.0):
    return {c: {k: [v] * 6 for k in ("immissione", "prelievo")} for c in ("non_impresa", "impresa")}


@unittest.skipUnless(MANCHE1.exists(), "registrazioni della manche 1 assenti")
class ReplayManche1(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.meteo = {}
        cls.oss = [json.loads(f.read_text()) for f in sorted(MANCHE1.glob("tick_*.json"))]

        def ctx_fn(obs, ms):
            ctx = contesto.prepara(obs, ms, CFG)
            cls.meteo[obs["tick"]] = ctx.get("meteo") or {}
            return ctx
        cls.r = prova_locale.replay_fedele(MANCHE1, verboso=False, ctx_fn=ctx_fn)

    # Dal 19/12 i tetti di spesa vincono sul limite per voce e sul pavimento di tenuta (strategia.decide):
    # il libro di cassa a ciclo chiuso dava −146.000 € a fine manche 1 con l'ordine opposto.
    @unittest.expectedFailure
    def test_nessuna_voce_cala_piu_del_15(self):
        for obs, d in zip(self.oss, self.r["decisioni"]):
            for c in ("non_impresa", "impresa"):
                for k in ("immissione", "prelievo"):
                    for o, n in zip(obs["cer"]["listino"][c][k], d["listino"][c][k]):
                        if o > 1e-4:
                            self.assertGreaterEqual(n, o * (1 - CFG.CALO_MAX_VOCE) - 1e-4,
                                                    f"turno {obs['tick']} {c}.{k}: {o} -> {n}")
                        if obs["tick"] < 2:  # prima dell'apertura solo aumenti
                            self.assertGreaterEqual(n, o - 1e-9)

    def test_partenza_sotto_il_listino_del_tag(self):
        # al turno 0 il tag partiva da 0,108 piatto (tagliato del 42% al turno 1): ora livello sostenibile
        imm = self.r["decisioni"][0]["listino"]["non_impresa"]["immissione"]
        self.assertLess(max(imm), 0.108)
        self.assertGreater(max(imm), 0.0)

    # Dal 19/12 i tetti di spesa vincono sul limite per voce e sul pavimento di tenuta (strategia.decide):
    # il libro di cassa a ciclo chiuso dava −146.000 € a fine manche 1 con l'ordine opposto.
    @unittest.expectedFailure
    def test_listino_imprese_mai_a_zero_con_industrie(self):
        for obs, d in zip(self.oss[1:], self.r["decisioni"][1:]):
            ind = sum(1 for m in obs["cer"]["members"] if m.get("type") == "piccola_industria")
            if ind:
                self.assertGreater(sum(d["listino"]["impresa"]["prelievo"]), 0.0, f"turno {obs['tick']}")

    # Dal 19/12 i tetti di spesa vincono sul limite per voce e sul pavimento di tenuta (strategia.decide):
    # il libro di cassa a ciclo chiuso dava −146.000 € a fine manche 1 con l'ordine opposto.
    @unittest.expectedFailure
    def test_valore_industrie_contro_miglior_concorrente(self):
        ok = tot = turni_ok = turni = 0
        for obs, d in zip(self.oss[2:], self.r["decisioni"][2:]):
            a = analisi.analizza(obs)
            membri = strategia._membri_attesi(a, obs, {"cfg": CFG})
            conc = strategia._listini_concorrenti(obs, obs["cer"]["id"])
            mesi = a.giorni / 30.4
            k = n = 0
            for m in membri:
                if m["tipo"] != "piccola_industria":
                    continue
                vn = (strategia._valore_listino(d["listino"], "impresa", m["imm"], m["pre"])
                      + d["permanenza"]["impresa_eur_mese"] * mesi)
                vc = max((strategia._valore_listino(lst, "impresa", m["imm"], m["pre"]) + p["impresa"] * mesi
                          for _, lst, p in conc), default=0.0)
                n += 1
                k += vn >= CFG.MARGINE_RETENTION * vc - 1e-6
            ok, tot = ok + k, tot + n
            if n:
                turni += 1
                turni_ok += k >= 0.75 * n
        # misurato il 19/12: 320 industrie-turno su 373 (86%), 17 turni su 23 con almeno 3/4, 12 con tutte.
        # Le altre sono oltre il tetto del 65% del valore in avanti (regola 6: si lasciano andare).
        self.assertGreaterEqual(ok / tot, 0.80)
        self.assertGreaterEqual(turni_ok / turni, 0.70)

    def test_maltempo_riconosciuto(self):
        for t in (3, 7, 16, 19):
            self.assertTrue(self.meteo[t].get("maltempo"), f"turno {t}: {self.meteo[t]}")
        for t in list(range(9, 16)) + [17, 18]:
            self.assertFalse(self.meteo[t].get("maltempo"), f"turno {t}: {self.meteo[t]}")


@unittest.skipUnless(MANCHE1.exists(), "registrazioni della manche 1 assenti")
class ReplaySpento(unittest.TestCase):
    def test_spento_25_su_25(self):
        r = prova_locale.replay_fedele(MANCHE1, spento=True, verboso=False)
        self.assertEqual(r["uguali"], r["totale"])
        self.assertEqual(r["totale"], 25)


class LimitaVariazione(unittest.TestCase):
    def _obs(self, v, aperto=True, tick=5):
        return {"tick": tick, "cer": {"listino": _listino(v)}, "limits": {"listino_max_eur_kwh": 0.3},
                "market": {"candidates": [{"id": "x", "cer_attuale": "cer_01"}] if aperto else []}}

    def _ctx(self, livello=None):
        ctx = {"cfg": CFG, "stato": {}}
        if livello:
            ctx["semaforo"] = {"livello": livello}
        return ctx

    def test_calo_e_aumento_limitati(self):
        lst = _listino(0.0)
        lst["impresa"]["immissione"] = [0.2] * 6
        prezzi.limita_variazione(lst, self._obs(0.1), self._ctx(), {})
        self.assertAlmostEqual(lst["non_impresa"]["prelievo"][0], 0.085, places=4)
        self.assertAlmostEqual(lst["impresa"]["immissione"][0], 0.13, places=4)

    def test_da_zero_primo_valore_ammesso(self):
        lst = _listino(0.07)
        prezzi.limita_variazione(lst, self._obs(0.0), self._ctx(), {})
        self.assertAlmostEqual(lst["impresa"]["prelievo"][2], 0.07, places=4)

    def test_prima_dell_apertura_solo_aumenti(self):
        lst = _listino(0.01)
        prezzi.limita_variazione(lst, self._obs(0.1, aperto=False), self._ctx(), {})
        self.assertAlmostEqual(lst["non_impresa"]["immissione"][0], 0.1, places=4)

    def test_tenuta_fa_da_pavimento(self):
        lst = _listino(0.0)
        info = {"C_tenuta_voci": {"impresa.prelievo.2": 0.2}}
        prezzi.limita_variazione(lst, self._obs(0.1), self._ctx(), info)
        self.assertAlmostEqual(lst["impresa"]["prelievo"][2], 0.2, places=4)   # oltre il +30% per tenere
        self.assertAlmostEqual(lst["impresa"]["prelievo"][1], 0.085, places=4)

    def test_rosso_un_solo_taglio(self):
        ctx = self._ctx("rosso")
        lst = _listino(0.0)
        prezzi.limita_variazione(lst, self._obs(0.1, tick=5), ctx, {})
        self.assertEqual(lst["non_impresa"]["immissione"][0], 0.0)            # primo turno rosso: taglio libero
        lst = _listino(0.0)
        prezzi.limita_variazione(lst, self._obs(0.1, tick=6), ctx, {})
        self.assertAlmostEqual(lst["non_impresa"]["immissione"][0], 0.085, places=4)
        lst = _listino(0.2)
        prezzi.limita_variazione(lst, self._obs(0.1, tick=7), ctx, {})
        self.assertAlmostEqual(lst["non_impresa"]["immissione"][0], 0.1, places=4)  # rosso: nessun aumento

    def test_giallo_sale_solo_la_tenuta(self):
        lst = _listino(0.2)
        info = {"C_tenuta_voci": {"impresa.prelievo.3": 0.15}}
        prezzi.limita_variazione(lst, self._obs(0.1), self._ctx("giallo"), info)
        self.assertAlmostEqual(lst["non_impresa"]["prelievo"][3], 0.1, places=4)
        self.assertAlmostEqual(lst["impresa"]["prelievo"][3], 0.15, places=4)


class Robustezza(unittest.TestCase):
    def test_dati_rotti_non_sollevano(self):
        for obs in ({}, {"tick": "x", "cer": None, "forecast": {"indice_solare": "rotto", "eventi": ["testo"]}},
                    {"tick": 3, "forecast": {"indice_solare": [[None, "NaN", -1, 5]], "primo_giorno": "boh"}}):
            r = meteo.riconosci(obs, {"cfg": CFG, "stato": {}})
            self.assertIn("p_maltempo", r)
            info = {}
            lst = _listino(0.05)
            prezzi.limita_variazione(lst, obs, {"cfg": CFG, "stato": {}}, info)
            self.assertEqual(len(lst["impresa"]["prelievo"]), 6)

    def test_evento_testo_conta_solo_presenza(self):
        obs = {"tick": 0, "tick_start": "2027-03-01", "tick_end": "2027-03-15",
               "forecast": {"primo_giorno": "2027-03-01", "indice_solare": [[0.3] * 24] * 15, "eventi": ["qualcosa"]}}
        r = meteo.riconosci(obs, {"cfg": CFG, "stato": {}})
        self.assertEqual(r["p_maltempo"], CFG.P_MALTEMPO_EVENTO)
        self.assertFalse(r["evento"])


if __name__ == "__main__":
    unittest.main()
