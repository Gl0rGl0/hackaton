"""Test offline del pacchetto B (cassa, semaforo, sociale, tetto premi, budget a impegni). Nessuna rete.
Avvio: .venv/bin/python -m unittest discover -s tests -v"""
import copy
import json
import sys
import unittest
from pathlib import Path

RADICE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RADICE))
sys.path.insert(1, str(RADICE / "tests" / "harness"))

from cer.osservazione import analisi  # noqa: E402
from cer import cassa  # noqa: E402
from cer import comuni  # noqa: E402
from cer import config  # noqa: E402
from cer import contesto  # noqa: E402
from cer import sicurezza  # noqa: E402
from cer import strategia  # noqa: E402
from cer.cassa import comune  # noqa: E402
from cer.cassa.disponibile import disponibile  # noqa: E402
from cer.sociale import puntuale  # noqa: E402
from cer.sociale.minimo import sociale_minimo  # noqa: E402

M1 = RADICE / "registrazioni" / "m261219-89cb5b"
INTERROTTA = RADICE / "registrazioni" / "m261219-373c76"
CFG = config.Config(USA_CRISI=True, USA_SOCIALE=True)


def carica(cartella: Path):
    ms = json.loads((cartella / "match_start.json").read_text())
    obs = [json.loads(f.read_text()) for f in sorted(cartella.glob("tick_*.json"))]
    return ms, obs


def contesti(cartella: Path):
    """Contesto di ogni turno, in ordine, con la storia del match (come in gara)."""
    contesto.azzera()
    ms, obs = carica(cartella)
    return ms, obs, [contesto.prepara(o, ms, CFG) for o in obs]


@unittest.skipUnless(M1.exists() and INTERROTTA.exists(), "registrazioni mancanti")
class Previsione(unittest.TestCase):
    def test_forma_e_errore_sulla_manche_1(self):
        ms, obs, ctxs = contesti(M1)
        errori = []
        for o, c in zip(obs, ctxs):
            p = c["previsione"]
            self.assertTrue(1 <= len(p["saldi"]) <= 3)
            for s in p["saldi"]:
                for k in ("data", "base", "prudente", "acconto", "premi", "rate", "gestione", "pavimento"):
                    self.assertIn(k, s)
                self.assertLessEqual(s["prudente"], s["base"] + 1e-6)
            s1 = p["saldi"][0]
            k = s1["tick"]
            if k + 1 < len(obs):
                acc = obs[k + 1]["cer"]["last_tick"]["movimenti_cents"].get("acconto", 0) / 100
                errori.append(abs(s1["base"] - comune.cassa_eur(obs[k + 1])) / max(acc, 1.0))
        # piano: errore medio entro il 15% dell'acconto del mese (misurato 14,3%)
        self.assertLess(sum(errori) / len(errori), 0.15)

    def test_rate_dei_bonus_dal_registro(self):
        # saldo di febbraio della manche 1: rate vere 742,95 € = un terzo dei bonus di gennaio (441,35, già noti)
        # più un terzo dei bonus delle offerte decise in questo turno (904,79 € accettati)
        ms, obs, ctxs = contesti(M1)
        s1 = ctxs[3]["previsione"]["saldi"][0]
        self.assertEqual(s1["data"], "2027-02-28")
        self.assertAlmostEqual(s1["rate"], 441.35, delta=0.5)
        s1 = cassa.previsione(obs[3], ctxs[3], nuovi_bonus=904.79)["saldi"][0]
        self.assertAlmostEqual(s1["rate"], 742.95, delta=0.5)
        # gestione: 200 + 0,8333 per membro
        self.assertAlmostEqual(s1["gestione"], 200 + 0.8333 * len(obs[3]["cer"]["members"]), delta=0.01)


@unittest.skipUnless(INTERROTTA.exists(), "registrazioni mancanti")
class Semaforo(unittest.TestCase):
    def test_prova_interrotta_arancione_prima_del_rosso(self):
        ms, obs, ctxs = contesti(INTERROTTA)
        livelli = [c["semaforo"]["livello"] for c in ctxs]
        # primo saldo con la cassa vera sotto il pavimento del giorno del saldo
        primo = None
        for t in range(1, len(obs)):
            mov = obs[t]["cer"]["last_tick"].get("movimenti_cents") or {}
            if "acconto" not in mov:
                continue
            fine = comuni.data(obs[t - 1]["tick_end"])
            giorno = max(comune.fine_mesi(comuni.data(obs[t - 1]["tick_start"]), fine))
            if comune.cassa_eur(obs[t]) < cassa.pavimento({"cfg": CFG}, giorno):
                primo = t - 1   # turno nel quale è arrivato quel saldo
                break
        self.assertIsNotNone(primo)
        allarme = next(i for i, x in enumerate(livelli) if x in ("arancione", "rosso"))
        self.assertLess(allarme, primo, f"livelli {livelli}, primo saldo sotto il pavimento al turno {primo}")

    def test_isteresi_e_ricalcolo_nello_stesso_turno(self):
        ms, obs, ctxs = contesti(INTERROTTA)
        c = ctxs[-1]
        a = cassa.semaforo(obs[-1], c)
        b = cassa.semaforo(obs[-1], c)
        self.assertEqual(a["livello"], b["livello"])

    def test_disponibile_senza_doppio_debito(self):
        ms, obs = carica(INTERROTTA)
        o = obs[4]   # cassa −1.566 €, debt_cents = −cash_cents
        vecchio = disponibile(o)
        cer = o["cer"]
        self.assertAlmostEqual(vecchio, cer["cash_cents"] / 100 - cer["debt_cents"] / 100 + 7500 - 1500)
        contesto.azzera()
        ctx = contesto.prepara(o, ms, CFG)
        nuovo = disponibile(o, ctx)
        # il nuovo non conta il debito due volte: al massimo cassa + ponte − riserva minima
        self.assertLessEqual(nuovo, cer["cash_cents"] / 100 + CFG.PONTE_FIDO_INIZIO_EUR - CFG.RISERVA_MIN_EUR + 1e-6)
        self.assertLessEqual(disponibile(o, ctx, rosso=False), nuovo + 1e-6)


@unittest.skipUnless(M1.exists(), "registrazioni mancanti")
class TettoPremi(unittest.TestCase):
    def _premi_e_acconto(self, o, ms):
        contesto.azzera()
        strategia._memoria.clear()
        ctx = contesto.prepara(o, ms, CFG)
        d = strategia.decide(o, None, ctx)
        a = analisi.analizza(o, None, ctx)
        membri = strategia._membri_attesi(a, o, ctx)
        gm = comune.giorni_mese(comuni.data(o["tick_start"]))
        premi = strategia.costo_listino(d["listino"], membri) / a.giorni * gm
        acconto = CFG.QUOTA_ACCONTO * cassa.entrata_turno(a) / a.giorni * gm
        return premi, acconto, ctx, d

    def test_cassa_finta_meno_6000(self):
        ms, obs = carica(M1)
        o = copy.deepcopy(obs[10])
        premi_vero, acconto, _, _ = self._premi_e_acconto(o, ms)
        o["cer"]["cash_cents"], o["cer"]["debt_cents"] = -600000, 600000
        premi, acconto2, ctx, d = self._premi_e_acconto(o, ms)
        self.assertEqual(ctx["semaforo"]["livello"], "rosso")
        self.assertLessEqual(premi, CFG.CRISI_PREMI_ROSSO * acconto2 * 1.001)   # arrotondamento a 4 decimali
        self.assertLess(premi, premi_vero)
        # in crisi: niente sociale oltre il minimo e solo offerte che si pagano da sole
        v = sicurezza.valida(d, o, [], ctx)
        self.assertLessEqual(v["sociale_eur"], round(sociale_minimo(o), 2) + 0.01)
        self.assertTrue(all(x["bonus_eur"] <= CFG.QUOTA_INGRESSO_EUR for x in v["offerte"]))
        # il listino resta fermo nei 3 turni dopo il taglio rosso
        self.assertGreaterEqual(ctx["stato"]["cassa"]["fermo_fino"], o["tick"] + 3)


@unittest.skipUnless(M1.exists(), "registrazioni mancanti")
class Sociale(unittest.TestCase):
    def test_ultimo_turno(self):
        ms, obs, ctxs = contesti(M1)
        o, c = obs[-1], ctxs[-1]
        self.assertTrue(cassa.ultimo_turno(o, c))
        soc = puntuale.sociale(o, None, {}, c)
        cassa0 = comune.cassa_eur(o)
        minimo = sociale_minimo(o)
        self.assertLessEqual(soc, max(minimo, cassa0 - CFG.SOCIALE_ULTIMO_MARGINE_EUR) + 0.01)
        dopo = cassa.previsione(o, c, sociale_turno=soc)["dopo_ultimo_saldo_base"]
        self.assertGreaterEqual(dopo, -0.01)
        # più del puntuale: si versa la cassa in eccesso
        ytd = o["cer"]["year_to_date"]
        self.assertGreater(soc, CFG.QUOTA_SOCIALE_BASE * ytd["incentivo_maturato"] - ytd["sociale"])
        # valida non lo taglia
        d = {"listino": o["cer"]["listino"], "permanenza": o["cer"]["permanenza"], "sociale_eur": soc}
        self.assertAlmostEqual(sicurezza.valida(d, o, [], c)["sociale_eur"], soc, delta=0.01)

    def test_ultimo_turno_con_poca_cassa(self):
        ms, obs = carica(M1)
        o = copy.deepcopy(obs[-1])
        o["cer"]["cash_cents"] = 250000
        contesto.azzera()
        c = contesto.prepara(o, ms, CFG)
        soc = puntuale.sociale(o, None, {}, c)
        self.assertLessEqual(soc, max(sociale_minimo(o), 2500 - CFG.SOCIALE_ULTIMO_MARGINE_EUR) + 0.01)
        dopo = cassa.previsione(o, c, sociale_turno=soc)["dopo_ultimo_saldo_base"]
        self.assertTrue(dopo >= -0.01 or soc <= sociale_minimo(o) + 0.01)

    def test_cassa_negativa_solo_minimo(self):
        ms, obs = carica(M1)
        o = copy.deepcopy(obs[12])
        o["cer"]["cash_cents"], o["cer"]["debt_cents"] = -100000, 100000
        contesto.azzera()
        c = contesto.prepara(o, ms, CFG)
        self.assertAlmostEqual(puntuale.sociale(o, None, {}, c), round(sociale_minimo(o), 2), delta=0.01)

    def test_puntuale_durante_l_anno(self):
        ms, obs, ctxs = contesti(M1)
        o, c = obs[16], ctxs[16]   # agosto, cassa 12.000 €
        ytd = o["cer"]["year_to_date"]
        punt = CFG.QUOTA_SOCIALE_BASE * ytd["incentivo_maturato"] - ytd["sociale"]
        soc = puntuale.sociale(o, None, {}, c)
        self.assertLessEqual(soc, max(punt, sociale_minimo(o)) + 0.01)
        self.assertGreaterEqual(soc, sociale_minimo(o) - 0.01)


class Robustezza(unittest.TestCase):
    def test_fixtures_senza_eccezioni(self):
        import fixtures
        from validatore import valida
        for o in fixtures.scenari() + [{}, {"tick": "x"}, {"cer": None, "tick": 3, "n_ticks": 4}]:
            contesto.azzera()
            strategia._memoria.clear()
            ctx = contesto.prepara(o, None, CFG)
            self.assertNotIn("errori", ctx, ctx.get("errori"))
            for fn in (cassa.previsione, cassa.semaforo, cassa.spendibile):
                fn(o, ctx)
            puntuale.sociale(o, None, {}, ctx)
            cassa.budget_offerte(o, None, {}, [], {}, 0.0, 0.0, ctx)
            disponibile(o, ctx)
            if "cer" in o and isinstance(o.get("cer"), dict):
                d = sicurezza.valida(strategia.decide(o, None, ctx), o, [], ctx)
                json.dumps(d, allow_nan=False)
                self.assertEqual(valida(d, o), [], o.get("tick"))
                d = sicurezza.decisione_riserva(o, ctx)
                self.assertEqual(valida(d, o), [])

    def test_ctx_vuoto(self):
        self.assertEqual(cassa.previsione({}, {}), {})
        self.assertEqual(cassa.semaforo(None, None)["livello"] in cassa.LIVELLI, True)
        self.assertIsInstance(cassa.spendibile({}, {}), float)


@unittest.skipUnless(M1.exists(), "registrazioni mancanti")
class Replay(unittest.TestCase):
    def test_spento_25_su_25(self):
        import prova_locale
        r = prova_locale.replay_fedele(M1, spento=True, verboso=False)
        self.assertEqual(r["uguali"], r["totale"])

    def test_acceso_senza_errori(self):
        import prova_locale
        ctxs = []

        def fn(o, ms):
            c = contesto.prepara(o, ms, CFG)
            ctxs.append(c)
            return c
        r = prova_locale.replay_fedele(M1, verboso=False, ctx_fn=fn)
        self.assertEqual(len(r["decisioni"]), 25)
        self.assertFalse([c.get("errori") for c in ctxs if c.get("errori")])
        totale = sum(d["sociale_eur"] for d in r["decisioni"])
        inc = json.loads((M1 / "tick_024.json").read_text())["cer"]["year_to_date"]["incentivo_maturato"]
        self.assertGreater(totale, 0.12 * inc)   # misurato: 31.954 € (14,5%) contro 26.408 € giocati


if __name__ == "__main__":
    unittest.main()
