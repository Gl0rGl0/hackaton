"""Test offline del pacchetto D (offerte sul valore in avanti, soglia di vantaggio, tetto al membro, campagne).
Nessuna rete. Avvio: .venv/bin/python -m unittest discover -s tests -v"""
import copy
import json
import random
import sys
import unittest
from pathlib import Path

RADICE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RADICE))
sys.path.insert(1, str(RADICE / "tests" / "harness"))

from cer.offerte import campagne  # noqa: E402
from cer import config  # noqa: E402
from cer import contesto  # noqa: E402
from cer.offerte import furto  # noqa: E402
import prova_locale  # noqa: E402
from cer import sicurezza  # noqa: E402
from cer import strategia  # noqa: E402

MANCHE1 = RADICE / "registrazioni" / "m261219-89cb5b"
CFG = config.Config(USA_FURTO=True, USA_CAMPAGNE=True)
AMPIO = 1e6
_cattura: dict = {}


def _replay():
    """Replay della manche 1 con furto e campagne: per ogni turno gli argomenti di furto.scegli (prima chiamata)."""
    if _cattura:
        return _cattura
    orig = furto.scegli

    def spia(a, obs, membri, listino, par, budget, ctx):
        t = int(obs.get("tick"))
        if t not in _cattura:
            _cattura[t] = (a, obs, membri, copy.deepcopy(listino), dict(par), budget, ctx)
        return orig(a, obs, membri, listino, par, budget, ctx)
    furto.scegli = spia
    try:
        r = prova_locale.replay_fedele(MANCHE1, verboso=False, ctx_fn=lambda o, ms: contesto.prepara(o, ms, CFG))
    finally:
        furto.scegli = orig
    _cattura["_decisioni"] = r["decisioni"]
    return _cattura


def _scegli(t, budget=AMPIO):
    a, obs, membri, listino, par, b, ctx = _replay()[t]
    return furto.scegli(a, obs, membri, listino, par, b if budget is None else budget, ctx), obs, listino, par, ctx


@unittest.skipUnless(MANCHE1.exists(), "registrazioni della manche 1 assenti")
class OfferteReplay(unittest.TestCase):
    def test_replay_spento_identico(self):
        r = prova_locale.replay_fedele(MANCHE1, spento=True, verboso=False)
        self.assertEqual(r["uguali"], r["totale"])

    def test_turno0_liberi(self):
        (off, info), obs, *_ = _scegli(0)
        bmax = obs["limits"]["bonus_max_eur"]
        per_id = {o["candidate_id"]: o["bonus_eur"] for o in off}
        tipi = {c["id"]: c["tipo"] for c in strategia.candidati_puliti(obs)}
        industrie = [i for i, t in tipi.items() if t == "piccola_industria"]
        self.assertTrue(industrie)
        for i in industrie:
            self.assertEqual(per_id.get(i), bmax, f"industria libera {i}")
        quota = {v["id"]: v["quota_al_membro"] for v in info["scelti"]}
        for i, b in per_id.items():
            if tipi[i] in ("pmi_consumatrice", "pmi_prosumer", "produttore_immissione_totale"):
                # almeno 100 €, salvo quando il tetto del 65% lo ferma prima
                self.assertTrue(b >= 100.0 or quota[i] >= CFG.QUOTA_MAX_AL_MEMBRO - 0.002, (i, b, quota[i]))
            if tipi[i].startswith("famiglia"):
                self.assertLessEqual(b, 20.0, i)
        n_az = sum(t in ("pmi_consumatrice", "pmi_prosumer", "produttore_immissione_totale") for t in tipi.values())
        n_az_off = sum(tipi[i] in ("pmi_consumatrice", "pmi_prosumer", "produttore_immissione_totale") for i in per_id)
        self.assertEqual(n_az_off + sum(m in ("oltre_tetto", "senza_margine") for m in info["esclusi_aziende"].values()),
                         n_az)

    def test_turno2_industrie_sopra_soglia(self):
        (off, info), obs, listino, par, ctx = _scegli(2)
        offerti = {o["candidate_id"] for o in off}
        ind = [c for c in strategia.candidati_puliti(obs) if c["tipo"] == "piccola_industria"]
        self.assertGreaterEqual(len(ind), 10)
        sopra = 0
        for c in ind:
            motivo = info["esclusi_aziende"].get(c["id"])
            if c["id"] in offerti:
                sopra += 1
            else:  # esclusa solo per listino, soglia di vantaggio o tetto del 65%
                self.assertIn(motivo, ("listino_sotto", "soglia_vantaggio", "oltre_tetto", "senza_margine"), c["id"])
        self.assertGreaterEqual(sopra, 5)
        bmax = obs["limits"]["bonus_max_eur"]
        for v in info["scelti"]:
            if v["tipo"] == "piccola_industria":
                self.assertLessEqual(v["bonus"], bmax)

    def test_mai_a_chi_paga_di_piu_e_tetto(self):
        for t in range(25):
            if t not in _replay():
                continue
            (off, info), obs, listino, par, ctx = _scegli(t)
            a = _replay()[t][0]
            membri = _replay()[t][2]
            conc = {i: (l, p) for i, l, p in strategia._listini_concorrenti(obs, obs["cer"]["id"])}
            solare = strategia._solare_fasce(obs)
            prof = strategia._profili_tipo(a, membri)
            cand = {c["id"]: c for c in strategia.candidati_puliti(obs)}
            mesi = a.giorni / 30.4
            for v in info["scelti"]:
                self.assertIsNotNone(v["quota_al_membro"])
                self.assertLessEqual(v["quota_al_membro"], CFG.QUOTA_MAX_AL_MEMBRO + 1e-6, (t, v["id"]))
                c = cand[v["id"]]
                if not c["cer_attuale"] or c["cer_attuale"] not in conc:
                    continue
                imm, pre = furto._kwh_candidato(c, a, solare, prof)
                cat = c["categoria"]
                nostro = strategia._valore_listino(listino, cat, imm, pre) + par["permanenza_eur_mese"] * mesi
                l, p = conc[c["cer_attuale"]]
                lui = strategia._valore_listino(l, cat, imm, pre) + p[cat] * mesi
                self.assertGreaterEqual(nostro + 1e-9, lui, (t, v["id"]))
                if not c["tipo"].startswith("famiglia"):
                    self.assertGreaterEqual(nostro + 1e-9, CFG.SOGLIA_VANTAGGIO * lui, (t, v["id"]))

    def test_tutti_gli_slot(self):
        for t in range(25):
            if t not in _replay():
                continue
            (off, info), obs, *_ = _scegli(t)
            if info["valutati"] >= 25:
                self.assertGreaterEqual(len(off), 25, f"turno {t}")

    def test_decisioni_replay_valide(self):
        from validatore import valida
        files = sorted(MANCHE1.glob("tick_*.json"))
        for f, d in zip(files, _replay()["_decisioni"]):
            obs = json.loads(f.read_text())
            self.assertEqual(valida(d, obs), [], f.name)

    def test_semaforo_rosso_solo_offerte_che_si_pagano(self):
        a, obs, membri, listino, par, b, ctx = _replay()[2]
        ctx2 = dict(ctx, semaforo={"livello": "rosso"})
        off, _ = furto.scegli(a, obs, membri, listino, par, AMPIO, ctx2)
        self.assertTrue(all(o["bonus_eur"] <= CFG.QUOTA_INGRESSO_EUR for o in off))
        ctx3 = dict(ctx, semaforo={"livello": "giallo"}, segnali={"piano_b": ["prudenza"]})
        off3, info3 = furto.scegli(a, obs, membri, listino, par, 1000.0, ctx3)
        self.assertLessEqual(info3["spesa_due_saldi"], 500.0 + 1e-6)
        self.assertEqual(campagne.decidi(obs, dict(ctx, semaforo={"livello": "giallo"}), AMPIO), [])


class Robustezza(unittest.TestCase):
    def test_dati_rotti_nessuna_eccezione(self):
        off, info = furto.scegli(None, {"tick": "x"}, [], {}, {}, 100.0, None)
        self.assertEqual(off, [])
        self.assertEqual(campagne.decidi(None, None, "x"), [])
        self.assertEqual(campagne.decidi({"tick": 3, "limits": {}}, {}, 100.0), [])

    def test_mille_decisioni_limiti_casuali(self):
        import fixtures
        from validatore import valida
        rnd = random.Random(7)
        problemi = []
        for i in range(1000):
            n_ticks = rnd.randint(3, 30)
            tick = rnd.randint(0, n_ticks - 1)
            obs = fixtures.osservazione(tick, n_ticks, rnd, cassa_eur=rnd.uniform(-8000, 20000),
                                        sporco=rnd.random() < 0.3, ostile=rnd.random() < 0.2)
            obs["match_id"] = f"casuale_{i}"
            lim = dict(obs["limits"])
            pmin = round(rnd.uniform(0.1, 3), 2)
            lim.update({"bonus_max_eur": rnd.choice([0, 20, 75, 150, 300, 1000]), "max_offerte": rnd.randint(0, 40),
                        "max_contatti": rnd.choice([0, 5, 50, 100, 500, 2000]), "puntata_min_eur": pmin,
                        "puntata_max_eur": pmin + rnd.choice([0, 0.5, 5]),
                        "tipi_candidato": rnd.sample(fixtures.TIPI, rnd.randint(1, len(fixtures.TIPI)))})
            obs["limits"] = lim
            obs["cer"]["missed_ticks"] = rnd.choice([0, 0, 0, 1])
            stato = {}
            ctx = {"cfg": CFG, "limiti": lim, "stato": stato,
                   "semaforo": {"livello": rnd.choice(["verde", "verde", "giallo", "rosso", None])}}
            d = strategia.decide(obs, None, ctx)
            for c in d["campagne"]:
                if c["tipo"] not in lim["tipi_candidato"] or not 1 <= c["contatti"] <= lim["max_contatti"] \
                        or not lim["puntata_min_eur"] <= c["puntata_eur"] <= lim["puntata_max_eur"]:
                    problemi.append((i, "campagna", c))
            if sum(c["contatti"] for c in d["campagne"]) > lim["max_contatti"]:
                problemi.append((i, "contatti"))
            if len({c["tipo"] for c in d["campagne"]}) != len(d["campagne"]):
                problemi.append((i, "tipo doppio"))
            e = valida(sicurezza.valida(d, obs, [], ctx), obs) + valida(d, obs)
            json.dumps(d, allow_nan=False)
            if e:
                problemi.append((i, e))
        self.assertEqual(problemi, [])


if __name__ == "__main__":
    unittest.main()
