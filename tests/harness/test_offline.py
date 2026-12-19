"""Passa ogni scenario per strategia.decide -> sicurezza.valida e per la riserva, poi il validatore severo.
Uso: python -I test_offline.py <repo> <cartella_fixture>"""
import json
import sys
from pathlib import Path

repo, cartella = Path(sys.argv[1]), Path(sys.argv[2])
sys.path.insert(0, str(repo))
sys.path.insert(1, str(Path(__file__).parent))
from cer import sicurezza  # noqa: E402
from cer import strategia  # noqa: E402
from validatore import valida  # noqa: E402

problemi = 0
for f in sorted(cartella.glob("tick_*.json")):
    obs = json.loads(f.read_text())
    for nome, fn in (("strategia", lambda o: sicurezza.valida(strategia.decide(o), o)),
                     ("riserva", sicurezza.decisione_riserva),
                     ("gemini_ostile", lambda o: sicurezza.valida(strategia.applica_proposta(strategia.decide(o), {
                         "prelievo_giorno_eur_kwh": 9, "immissione_sera_eur_kwh": "NaN", "sociale_extra_eur": 1e9,
                         "offerte": [{"candidate_id": "p9999", "bonus_eur": 5000}, {"candidate_id": "p0001", "bonus_eur": -3},
                                     "x", {"candidate_id": None}]}), o))):
        try:
            d = fn(obs)
            json.dumps(d, allow_nan=False)
            e = valida(d, obs)
        except Exception as ex:  # noqa: BLE001
            e = [f"ECCEZIONE {ex!r}"]
            d = None
        stato = "OK " if not e else "ERR"
        problemi += bool(e)
        riass = "" if d is None else f"offerte={[(o['candidate_id'], o['bonus_eur']) for o in d['offerte']]} sociale={d['sociale_eur']} pre_giorno={d['listino']['non_impresa']['prelievo'][2]}"
        print(f"{stato} {f.stem} {nome:13s} {riass} {e if e else ''}")
print("problemi:", problemi)
