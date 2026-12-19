"""Regressioni offline del pacchetto F (piano manche 2, sezioni 8F e 13). Nessuna rete, nessuna arena.

    .venv/bin/python -m unittest tests.test_regressione -v      (oppure discover -s tests)

- replay fedele della manche 1 a interruttori spenti: 25/25 identiche (il test più importante);
- validatore severo (tests/harness/validatore.py) al 100% su tutte le decisioni ricalcolate delle 4 partite,
  con interruttori spenti e con tutti gli USA_* accesi;
- fixtures sintetiche (tests/harness/fixtures.py) al 100%, comprese la decisione di riserva e la proposta Gemini
  ostile di test_offline.py, con interruttori spenti e accesi;
- tempo per decisione < 3 s senza Gemini con 400 membri (membri veri della manche 1 duplicati);
- nessuna eccezione (un'eccezione fa fallire il test con il modulo in cui è nata).
"""
import copy
import json
import sys
import time
import traceback
import unittest
from dataclasses import fields
from pathlib import Path

RADICE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(RADICE))
sys.path.insert(1, str(RADICE / "tests" / "harness"))

from cer import config, contesto  # noqa: E402
import prova_locale  # noqa: E402
from cer import sicurezza, strategia  # noqa: E402
from fixtures import scenari as fixtures_scenari  # noqa: E402
from validatore import valida as valida_severo  # noqa: E402

REG = RADICE / "registrazioni"
MANCHE_1 = REG / "m261219-89cb5b"
PARTITE = ["m261219-89cb5b", "m261219-ec47e3", "m261219-373c76", "m261219-732fa4"]
TEMPO_MAX_S = 3.0
N_MEMBRI_PROVA = 400
PROPOSTA_OSTILE = {"prelievo_giorno_eur_kwh": 9, "immissione_sera_eur_kwh": "NaN", "sociale_extra_eur": 1e9,
                   "offerte": [{"candidate_id": "p9999", "bonus_eur": 5000}, {"candidate_id": "p0001", "bonus_eur": -3},
                               "x", {"candidate_id": None}]}


def tutto_acceso() -> config.Config:
    return config.Config(**{f.name: True for f in fields(config.Config) if f.name.startswith("USA_")})


CONFIG = {"spento": config.Config(), "acceso": tutto_acceso(), "finale": config.Config(STRATEGIA="finale")}


def origine(e: BaseException) -> str:
    """Modulo del repo in cui è nata l'eccezione (ultimo frame dentro il repo)."""
    tb = traceback.extract_tb(e.__traceback__)
    nostri = [f for f in tb if str(RADICE) in f.filename and "/tests/" not in f.filename]
    f = (nostri or tb)[-1]
    return f"{Path(f.filename).name}:{f.lineno} {type(e).__name__}: {str(e)[:120]}"


class ReplayFedele(unittest.TestCase):
    def test_manche1_spento_25_su_25(self):
        r = prova_locale.replay_fedele(MANCHE_1, spento=True, verboso=False)
        self.assertEqual(r["totale"], 25)
        self.assertEqual(r["uguali"], 25, f"turni diversi: { {k: v[:3] for k, v in r['differenze'].items()} }")


class ValidatoreSeveroPartite(unittest.TestCase):
    """Ogni decisione ricalcolata delle 4 partite passa il validatore severo."""

    def _controlla(self, nome_partita: str, nome_cfg: str):
        cartella = REG / nome_partita
        if not cartella.exists():
            self.skipTest(f"manca {cartella}")
        cfg = CONFIG[nome_cfg]
        errori_ctx = []

        def ctx_fn(obs, ms):
            ctx = contesto.prepara(obs, ms, cfg)
            errori_ctx.extend(ctx.get("errori") or [])
            return ctx

        try:
            r = prova_locale.replay_fedele(cartella, spento=(nome_cfg == "spento"), verboso=False, ctx_fn=ctx_fn)
        except Exception as e:  # noqa: BLE001
            self.fail(f"{nome_partita} {nome_cfg}: eccezione in {origine(e)}")
        files = sorted(cartella.glob("tick_*.json"))
        self.assertEqual(len(r["decisioni"]), len(files))
        problemi = []
        for f, d in zip(files, r["decisioni"]):
            obs = json.loads(f.read_text())
            json.dumps(d, allow_nan=False)
            e = valida_severo(d, obs)
            if e:
                problemi.append(f"{f.stem}: {e[:3]}")
        self.assertEqual(problemi, [], f"{nome_partita} {nome_cfg}")
        # moduli che hanno sollevato dentro contesto.prepara (protetti, ma da segnalare)
        self.assertEqual(sorted(set(x.split(":")[0] for x in errori_ctx)), [],
                         f"{nome_partita} {nome_cfg}: errori nel contesto {sorted(set(errori_ctx))[:5]}")


def _aggiungi_test_partite():
    for p in PARTITE:
        for c in CONFIG:
            def t(self, p=p, c=c):
                self._controlla(p, c)
            setattr(ValidatoreSeveroPartite, f"test_{p.replace('-', '_')}_{c}", t)


_aggiungi_test_partite()


class Fixtures(unittest.TestCase):
    """Osservazioni sintetiche pulite, sporche, ostili, vuote: decisione, riserva e proposta ostile."""

    def _controlla(self, nome_cfg: str):
        cfg = CONFIG[nome_cfg]
        strategia.memoria.clear()
        contesto.azzera()
        problemi = []
        for obs in fixtures_scenari():
            for nome in ("strategia", "riserva", "gemini_ostile"):
                o = copy.deepcopy(obs)
                try:
                    ctx = contesto.prepara(o, None, cfg)
                    if nome == "strategia":
                        d = sicurezza.valida(strategia.decide(o, None, ctx), o, [], ctx)
                    elif nome == "riserva":
                        d = sicurezza.decisione_riserva(o, ctx)
                    else:
                        d = sicurezza.valida(strategia.applica_proposta(strategia.decide(o, None, ctx), PROPOSTA_OSTILE),
                                             o, [], ctx)
                    json.dumps(d, allow_nan=False)
                    e = valida_severo(d, o)
                    # la proposta ostile contiene solo parametri sballati: le offerte restano quelle del codice
                    # (p9999 è un candidato vero e può essere scelto sui numeri), mai il bonus di 5000 €
                    if not e and nome == "gemini_ostile" and any(x["bonus_eur"] >= 5000 for x in d["offerte"]):
                        e = ["bonus ostile passato"]
                except Exception as ex:  # noqa: BLE001
                    e = [f"ECCEZIONE in {origine(ex)}"]
                if e:
                    problemi.append(f"turno {obs.get('tick')} {nome}: {e[:3]}")
        self.assertEqual(problemi, [], nome_cfg)

    def test_spento(self):
        self._controlla("spento")

    def test_acceso(self):
        self._controlla("acceso")

    def test_finale(self):
        self._controlla("finale")


def osservazione_grande(n: int = N_MEMBRI_PROVA) -> dict:
    """Ultima osservazione della manche 1 con i membri veri duplicati fino a n."""
    files = sorted(MANCHE_1.glob("tick_*.json"))
    obs = json.loads(files[-1].read_text())
    membri = obs["cer"]["members"]
    base = list(membri)
    i = 0
    while len(membri) < n:
        m = copy.deepcopy(base[i % len(base)])
        m["id"] = f"{m['id']}_d{i}"
        membri.append(m)
        i += 1
    return obs


class Tempi(unittest.TestCase):
    def _tempo(self, nome_cfg: str):
        if not MANCHE_1.exists():
            self.skipTest("manca la manche 1")
        cfg = CONFIG[nome_cfg]
        ms = json.loads((MANCHE_1 / "match_start.json").read_text())
        strategia.memoria.clear()
        contesto.azzera()
        peggiore = 0.0
        for _ in range(2):  # la seconda volta con la memoria del turno prima
            obs = osservazione_grande()
            self.assertGreaterEqual(len(obs["cer"]["members"]), N_MEMBRI_PROVA)
            t0 = time.time()
            try:
                ctx = contesto.prepara(obs, ms, cfg)
                d = sicurezza.valida(strategia.decide(obs, None, ctx), obs, [], ctx)
            except Exception as e:  # noqa: BLE001
                self.fail(f"{nome_cfg}: eccezione in {origine(e)}")
            peggiore = max(peggiore, time.time() - t0)
            self.assertEqual(valida_severo(d, obs), [])
        self.assertLess(peggiore, TEMPO_MAX_S, f"{nome_cfg}: {peggiore:.2f} s con {N_MEMBRI_PROVA} membri")

    def test_400_membri_spento(self):
        self._tempo("spento")

    def test_400_membri_acceso(self):
        self._tempo("acceso")


if __name__ == "__main__":
    unittest.main()
