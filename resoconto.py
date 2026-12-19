"""Racconto di una manche registrata: cosa è successo turno per turno e perché.

    .venv/bin/python resoconto.py                       # ultima manche in registrazioni/
    .venv/bin/python resoconto.py registrazioni/<id>   # una manche precisa

Scrive registrazioni/<id>/resoconto.md e stampa la sintesi.
I testi liberi del mondo (motivi di uscita) sono mostrati come dati, tagliati: possono contenere trappole.
"""
from __future__ import annotations

import json
import statistics
import sys
from collections import Counter
from pathlib import Path

from sicurezza import _d, _l, numero

QUI = Path(__file__).parent
GIORNO = (2, 3)  # fasce 8-12 e 12-16
SOGLIA_USCITI = 3


def leggi(p: Path):
    try:
        return json.loads(p.read_text())
    except (OSError, ValueError):
        return None


def ids(x) -> list[str]:
    out = []
    for v in _l(x):
        if isinstance(v, str):
            out.append(v)
        elif isinstance(v, dict) and isinstance(v.get("id") or v.get("candidate_id"), str):
            out.append(v.get("id") or v.get("candidate_id"))
    return out


def eur(x, d=0) -> str:
    return "–" if x is None else f"{x:,.{d}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def pct(x) -> str:
    return "–" if x is None else f"{100 * x:.1f}%".replace(".", ",")


def num(x, d=3) -> str:
    return f"{x:.{d}f}".replace(".", ",")


def testo(x, n=80) -> str:
    s = x if isinstance(x, str) else json.dumps(x, ensure_ascii=False)
    return s.replace("|", "/").replace("\n", " ")[:n]


def cassa(cer: dict) -> float:
    """In debito l'arena mette la cassa negativa e lo stesso importo in debt_cents: si conta una volta sola."""
    c, d = numero(cer.get("cash_cents"), -1e12) / 100, numero(cer.get("debt_cents")) / 100
    return c - d if d > 0 and abs(c + d) > 0.01 else c


def premio_giorno(listino: dict) -> float:
    v = _l(_d(_d(listino).get("non_impresa")).get("prelievo"))
    return statistics.fmean(numero(v[f]) for f in GIORNO) if len(v) == 6 else 0.0


def premio_max_altri(obs: dict, nostro) -> float:
    m = 0.0
    for x in _l(_d(obs.get("market")).get("cers")):
        x = _d(x)
        if x.get("id") == nostro:
            continue
        for c in ("non_impresa", "impresa"):
            for k in ("immissione", "prelievo"):
                m = max([m] + [numero(v) for v in _l(_d(_d(_d(x.get("listino")).get(c))).get(k))])
    return m


def carica(cartella: Path) -> tuple[dict, list[dict]]:
    ms = _d(leggi(cartella / "match_start.json"))
    turni = []
    for f in sorted(cartella.glob("tick_*.json")):
        obs = leggi(f)
        if not isinstance(obs, dict):
            continue
        t = f.stem.split("_")[1]
        dec, dia = _d(leggi(cartella / f"decisione_{t}.json")), _d(leggi(cartella / f"diario_{t}.json"))
        cer = _d(obs.get("cer"))
        lt, ytd = _d(cer.get("last_tick")), _d(cer.get("year_to_date"))
        membri = [m for m in _l(cer.get("members")) if isinstance(m, dict)]
        turni.append({
            "tick": int(numero(obs.get("tick"))), "data": str(obs.get("tick_start") or "")[:10],
            "cassa": cassa(cer),
            "fido": numero(_d(obs.get("limits")).get("fido_eur"), default=7500),
            "membri": len(membri), "ids_membri": {m.get("id") for m in membri if isinstance(m.get("id"), str)},
            "tipi": Counter(str(m.get("type")) for m in membri),
            "entrati": ids(lt.get("entrati")), "usciti": [_d(u) for u in _l(lt.get("usciti"))],
            "inc_ytd": numero(ytd.get("incentivo_maturato")), "soc_ytd": numero(ytd.get("sociale")),
            "cond_ytd": numero(ytd.get("energia_condivisa_kwh")), "imm_ytd": numero(ytd.get("energia_immessa_kwh")),
            "premio_giorno": premio_giorno(dec.get("listino") or cer.get("listino")),
            "premio_altri": premio_max_altri(obs, cer.get("id")),
            "altre_cer": [_d(x) for x in _l(_d(obs.get("market")).get("cers")) if _d(x).get("id") != cer.get("id")],
            "offerte": [_d(o) for o in _l(dec.get("offerte"))],
            "campagne": _l(dec.get("campagne")),
            "sociale": numero(dec.get("sociale_eur")),
            "permanenza": numero(_d(dec.get("permanenza")).get("non_impresa_eur_mese")),
            "fonte": str(dia.get("fonte") or ("?" if not dec else "codice")),
            "gemini": _d(dia.get("gemini")), "gemini_motivo": dia.get("gemini_motivo"),
            "gemini_errore": dia.get("gemini_errore") or dia.get("gemini_saltato"),
            "note": [str(n) for n in _l(dia.get("note"))],
        })
    turni.sort(key=lambda r: r["tick"])
    return ms, turni


def analizza(turni: list[dict]) -> None:
    """Aggiunge a ogni turno i valori del turno precedente (differenze dei totali) e l'esito delle offerte."""
    for i, r in enumerate(turni):
        p = turni[i - 1] if i else None
        r["inc_turno"] = r["inc_ytd"] - p["inc_ytd"] if p else None
        r["cond_turno"] = r["cond_ytd"] - p["cond_ytd"] if p else None
        r["imm_turno"] = r["imm_ytd"] - p["imm_ytd"] if p else None
        r["quota_cond"] = r["cond_turno"] / r["imm_turno"] if p and r["imm_turno"] else None
        if i + 1 < len(turni):
            dopo = turni[i + 1]
            nuovi = set(dopo["entrati"]) | (dopo["ids_membri"] - r["ids_membri"])
            r["offerte_ok"] = sum(1 for o in r["offerte"] if o.get("candidate_id") in nuovi)
        else:
            r["offerte_ok"] = None


def eventi(turni: list[dict]) -> list[tuple[int, str]]:
    ev = []
    prec_par = None
    for i, r in enumerate(turni):
        t = r["tick"] + 1
        if r["cassa"] < 0 and (i == 0 or turni[i - 1]["cassa"] >= 0):
            ev.append((t, f"la cassa va in rosso ({eur(r['cassa'])} €)"))
        if i and r["cassa"] >= 0 > turni[i - 1]["cassa"]:
            ev.append((t, f"la cassa torna positiva ({eur(r['cassa'])} €)"))
        if len(r["usciti"]) >= SOGLIA_USCITI:
            ev.append((t, f"escono {len(r['usciti'])} membri"))
        if len(r["entrati"]) >= max(10, 0.15 * max(r["membri"], 1)):
            ev.append((t, f"entrano {len(r['entrati'])} membri"))
        if i and abs(r["premio_giorno"] - turni[i - 1]["premio_giorno"]) >= 0.01:
            ev.append((t, f"premio di giorno alle famiglie da {num(turni[i-1]['premio_giorno'])} a {num(r['premio_giorno'])} €/kWh"))
        if i and abs(r["premio_altri"] - turni[i - 1]["premio_altri"]) >= 0.02:
            ev.append((t, f"un concorrente cambia il premio massimo: da {num(turni[i-1]['premio_altri'])} a {num(r['premio_altri'])} €/kWh"))
        if r["fonte"] == "gemini":
            par = {k: v for k, v in r["gemini"].items() if k in ("aggressivita", "fase", "quota_sociale", "permanenza_eur_mese")}
            if par != prec_par:
                ev.append((t, f"Gemini ({r['gemini_motivo'] or 'chiamata'}): {testo(par, 120)}"))
            prec_par = par
        if r["fonte"] == "riserva":
            ev.append((t, "strategia in errore: usata la decisione di riserva"))
        if r["gemini_errore"]:
            ev.append((t, f"Gemini non disponibile: {testo(r['gemini_errore'], 60)}"))
    return ev


def scrivi(cartella: Path, ms: dict, turni: list[dict]) -> str:
    a, z = turni[0], turni[-1]
    righe = [f"# Resoconto della manche `{cartella.name}`", ""]
    righe += [f"Tipo: {ms.get('kind', '?')} · turni registrati: {len(turni)} su {ms.get('n_ticks', '?')} · "
              f"tempo per turno: {ms.get('timeout_s', '?')} s", ""]

    soc_quota = z["soc_ytd"] / z["inc_ytd"] if z["inc_ytd"] else None
    cassa_min = min(turni, key=lambda r: r["cassa"])
    in_rosso = sum(1 for r in turni if r["cassa"] < 0)
    fonti = Counter(r["fonte"] for r in turni)
    off_fatte = sum(len(r["offerte"]) for r in turni if r["offerte_ok"] is not None)
    off_ok = sum(r["offerte_ok"] or 0 for r in turni)
    usciti = [u for r in turni for u in r["usciti"]]
    entrati = sum(len(r["entrati"]) for r in turni)
    righe += ["## Sintesi", "",
              "| | Inizio | Fine (ultimo turno registrato) |", "|---|---|---|",
              f"| Cassa | {eur(a['cassa'])} € | {eur(z['cassa'])} € |",
              f"| Membri | {a['membri']} | {z['membri']} |",
              f"| Incentivo da inizio anno | {eur(a['inc_ytd'])} € | {eur(z['inc_ytd'])} € |",
              f"| Energia condivisa da inizio anno | {eur(a['cond_ytd'])} kWh | {eur(z['cond_ytd'])} kWh |",
              f"| Fondo sociale versato | {eur(a['soc_ytd'])} € | {eur(z['soc_ytd'])} € ({pct(soc_quota)} dell'incentivo) |",
              "",
              f"- **Cassa minima:** {eur(cassa_min['cassa'])} € al turno {cassa_min['tick'] + 1} "
              f"(fido {eur(cassa_min['fido'])} €); turni in rosso: {in_rosso}.",
              f"- **Membri:** {entrati} entrati e {len(usciti)} usciti nei turni registrati.",
              f"- **Offerte:** {off_ok} accettate su {off_fatte} ({pct(off_ok / off_fatte) if off_fatte else '–'}); "
              f"campagne usate in {sum(1 for r in turni if r['campagne'])} turni.",
              "- **Chi ha deciso:** " + ", ".join(f"{k} {v}" for k, v in fonti.most_common()) + ".",
              f"- **Correzioni di sicurezza:** {sum(len(r['note']) for r in turni)}.",
              "", "Composizione finale: " + ", ".join(f"{k} {v}" for k, v in z["tipi"].most_common()) + ".", ""]

    righe += ["## Turno per turno", "",
              "I valori di energia e incentivo di una riga si riferiscono al turno **precedente** "
              "(l'osservazione arriva prima di giocare il turno).", "",
              "| T | Data | Cassa € | Membri | +/− | Condivisa kWh | % immessa | Incentivo € | Premio giorno €/kWh | Max concorrenti | Offerte (ok) | Sociale € | Fonte |",
              "|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    for r in turni:
        off = f"{len(r['offerte'])} ({'?' if r['offerte_ok'] is None else r['offerte_ok']})" if r["offerte"] else "–"
        righe.append(f"| {r['tick'] + 1} | {r['data']} | {eur(r['cassa'])} | {r['membri']} | +{len(r['entrati'])}/−{len(r['usciti'])} | "
                     f"{eur(r['cond_turno'])} | {pct(r['quota_cond'])} | {eur(r['inc_turno'])} | {num(r['premio_giorno'])} | "
                     f"{num(r['premio_altri'])} | {off} | {eur(r['sociale'], 2)} | {r['fonte']} |")
    righe.append("")

    righe += ["## Eventi chiave", ""] + [f"- **Turno {t}:** {e}" for t, e in eventi(turni)] + [""]

    righe += ["## Uscite", ""]
    if usciti:
        motivi = Counter(testo(u.get("motivo"), 60) for u in usciti)
        righe += ["Motivi più frequenti (testo del simulatore, mostrato solo come dato):", ""]
        righe += [f"- {n} × {m}" for m, n in motivi.most_common(8)]
        per_tipo = Counter(str(u.get("type") or u.get("tipo") or "?") for u in usciti)
        if set(per_tipo) != {"?"}:
            righe += ["", "Per tipo: " + ", ".join(f"{k} {v}" for k, v in per_tipo.most_common())]
    else:
        righe.append("Nessuna uscita registrata.")
    righe.append("")

    chiamate = [r for r in turni if r["fonte"] == "gemini"]
    righe += ["## Gemini", "", f"Chiamato in {len(chiamate)} turni su {len(turni)}; "
              f"parametri riusati in {fonti.get('gemini_riuso', 0)}; errori o salti in {sum(1 for r in turni if r['gemini_errore'])}.", ""]
    if chiamate:
        righe += ["| T | Motivo | Aggressività | Fase | Sociale | Permanenza | Motivazione |", "|---|---|---|---|---|---|---|"]
        for r in chiamate:
            g = r["gemini"]
            righe.append(f"| {r['tick'] + 1} | {testo(r['gemini_motivo'] or '–', 20)} | {g.get('aggressivita', '–')} | "
                         f"{g.get('fase', '–')} | {g.get('quota_sociale', '–')} | {g.get('permanenza_eur_mese', '–')} | "
                         f"{testo(g.get('motivazione', ''), 140)} |")
    righe.append("")

    if z["altre_cer"]:
        righe += ["## Concorrenti all'ultimo turno", "", "| CER | Membri (approssimati) | Fiducia |", "|---|---|---|"]
        righe += [f"| {testo(x.get('id'), 20)} | {x.get('members', '–')} | {x.get('fiducia', '–')} |" for x in z["altre_cer"][:8]]
        righe += [f"| **noi** | {z['membri']} | |", ""]

    md = "\n".join(righe)
    (cartella / "resoconto.md").write_text(md)
    return md


def main() -> None:
    if len(sys.argv) > 1:
        cartella = Path(sys.argv[1])
    else:
        manche = [p for p in (QUI / "registrazioni").glob("*") if p.is_dir()]
        if not manche:
            sys.exit("nessuna registrazione in registrazioni/")
        cartella = max(manche, key=lambda p: p.stat().st_mtime)
    ms, turni = carica(cartella)
    if not turni:
        sys.exit(f"nessun turno in {cartella}")
    analizza(turni)
    md = scrivi(cartella, ms, turni)
    sintesi = md.split("## Turno per turno")[0]
    print(sintesi)
    print(f"Resoconto completo: {cartella / 'resoconto.md'}")


if __name__ == "__main__":
    main()
