"""Simula regole diverse per il fondo sociale sulle partite registrate e scrive report_curva_sociale.md.

    .venv/bin/python curva_sociale.py

Ipotesi: cambiare il sociale sposta solo la cassa (membri, energia e offerte restano quelli giocati).
Per questo i risultati sono una stima: con meno cassa la strategia avrebbe fatto meno offerte.
Nota: quando siamo in debito l'arena mette la cassa negativa e lo stesso importo in debt_cents,
quindi qui si usa solo cash_cents.
"""
from __future__ import annotations

import json
from pathlib import Path

QUI = Path(__file__).parent
FIDO = 7500.0
MINIMO_LEGALE = 0.05 * 1.05   # come sicurezza.sociale_minimo
INTERESSE_GIORNO = 0.00051    # stimato dalla prova: 112 € su ~8.700 €·turno di debito (turni da 25 giorni)

# fine anno dal report del portale: le registrazioni si fermano prima dell'ultimo turno
PARTITE = {
    "m261219-ec47e3": {"nome": "Prova valida (1,73)", "incentivo": 79_691.96 + 19_923.00,
                       "conguaglio": 19_923.00, "sociale": 7_552.03, "cassa_finale": 19_025.43},
    "m261219-89cb5b": {"nome": "Manche 1", "incentivo": 176_702.06 + 44_175.48,
                       "conguaglio": 44_175.48, "sociale": 26_407.71, "cassa_finale": 48_302.36},
}
# quanto costa un punto (stima grezza da sandbox e prova, mondi diversi): vedi il report
EURO_PER_PUNTO_SOCIALE = (2_000, 4_000)
EURO_PER_PUNTO_ECONOMICO = (10_000, 40_000)


def carica(mid: str) -> tuple[dict, list[dict]]:
    cart = QUI / "registrazioni" / mid
    ms = json.loads((cart / "match_start.json").read_text())
    turni = []
    for f in sorted(cart.glob("tick_*.json")):
        o = json.loads(f.read_text())
        d = json.loads((cart / f.name.replace("tick_", "decisione_")).read_text())
        y = o["cer"]["year_to_date"]
        turni.append({"t": o["tick"], "cassa": o["cer"]["cash_cents"] / 100,
                      "inc": y.get("incentivo_maturato", 0.0), "soc": d["sociale_eur"]})
    return ms, turni


# ------------------------------------------------------------------ regole

def regola_attuale(t, n, s):
    return s["soc_giocato"]


def svuota_fine(margine: float):
    """Come giocato, ma all'ultimo turno si versa la cassa fino a `margine` € dal fido."""
    def r(t, n, s):
        if t < n - 1:
            return s["soc_giocato"]
        spazio = s["cassa"] + FIDO - margine - max(0.0, -s["netto_prec"])
        return max(s["soc_giocato"], spazio)
    return r


def curva(q0: float, q1: float, margine_fine: float | None, riserva: float = 3000.0):
    """Quota dell'incentivo che sale da q0 a q1 durante l'anno, pagata a rate e solo se la cassa lo permette;
    se margine_fine non è None, all'ultimo turno si svuota la cassa fino a quel margine dal fido."""
    def r(t, n, s):
        minimo = max(0.0, MINIMO_LEGALE * s["inc"] - s["versato"])
        if margine_fine is not None and t == n - 1:
            spazio = s["cassa"] + FIDO - margine_fine - max(0.0, -s["netto_prec"])
            return max(minimo, spazio)
        q = q0 + (q1 - q0) * t / max(n - 1, 1)
        ritardo = max(0.0, q * s["inc"] - s["versato"])
        disponibile = max(0.0, s["cassa"] + FIDO - 1500 - riserva)
        return max(minimo, min(0.5 * ritardo, 0.2 * disponibile))
    return r


REGOLE = {
    "Come giocato": regola_attuale,
    "Come giocato + svuoto la cassa all'ultimo turno": svuota_fine(4000),
    "Curva 8% → 16% + svuoto all'ultimo turno": curva(0.08, 0.16, 4000),
    "Curva 10% → 20% + svuoto all'ultimo turno": curva(0.10, 0.20, 4000),
}


def simula(turni: list[dict], fine: dict, regola, giorni: float) -> dict:
    n = len(turni)
    extra_cum, versato, interessi = 0.0, 0.0, 0.0
    cassa_min, turno_min, rifiutato = float("inf"), None, 0.0
    for i, r in enumerate(turni):
        cassa = r["cassa"] - extra_cum - interessi
        netto_prec = (r["cassa"] - turni[i - 1]["cassa"] + turni[i - 1]["soc"]) if i else 0.0
        s = {"cassa": cassa, "inc": r["inc"], "versato": versato, "soc_giocato": r["soc"], "netto_prec": netto_prec}
        voglio = regola(r["t"], n, s)
        # oltre il fido il versamento non passa
        paga = max(0.0, min(voglio, cassa + FIDO))
        rifiutato += voglio - paga
        if cassa - paga < cassa_min:
            cassa_min, turno_min = cassa - paga, r["t"] + 1
        versato += paga
        extra_cum += paga - r["soc"]
        # interessi in più sul debito in più (fino al turno dopo)
        debito_vero = max(0.0, -r["cassa"])
        debito_sim = max(0.0, -(cassa - paga + r["soc"]))
        interessi += INTERESSE_GIORNO * giorni * max(0.0, debito_sim - debito_vero)
    sociale = fine["sociale"] + extra_cum
    cassa_finale = fine["cassa_finale"] - extra_cum - interessi
    return {"sociale": sociale, "quota": sociale / fine["incentivo"], "cassa_finale": cassa_finale,
            "cassa_min": cassa_min, "turno_min": turno_min, "interessi": interessi, "rifiutato": rifiutato,
            "extra": extra_cum}


def delta_punti(d_soc: float, d_cassa: float) -> tuple[float, float]:
    """Variazione del totale (sociale 25%, economico 40%) nel caso peggiore e migliore."""
    peggio = 0.25 * d_soc / EURO_PER_PUNTO_SOCIALE[1] + 0.4 * d_cassa / EURO_PER_PUNTO_ECONOMICO[0]
    meglio = 0.25 * d_soc / EURO_PER_PUNTO_SOCIALE[0] + 0.4 * d_cassa / EURO_PER_PUNTO_ECONOMICO[1]
    return peggio, meglio


def pct(x: float) -> str:
    return f"{100 * x:.1f}%".replace(".", ",")


def eur(x: float) -> str:
    return f"{x:,.0f}".replace(",", ".")


NOTE = """## Cosa si vede

**Conta soprattutto l'ultimo turno.** Nella Manche 1, versando all'ultimo turno la cassa disponibile
(tenendo 4.000 € di margine dal fido) il sociale passa da circa 26.400 a 35.400 € (dal 12% al 16%
dell'incentivo). La cassa finale scende da 48.300 a 39.300 €, ma resta ampia perché dopo l'ultimo
turno arriva il conguaglio (44.000 €), che con le regole attuali rimane fermo in cassa.

**Con lo svuotamento finale, la curva durante l'anno non cambia il totale.** Nella Manche 1 le tre
regole con svuotamento danno lo stesso risultato: versare di più durante l'anno lascia solo meno cassa
da versare alla fine. La curva serve quando alla fine non c'è spazio, come nella prova, che chiudeva
in debito: lì la curva 8% → 16% porta il sociale da 7.550 a circa 9.800 €, con una cassa minima di
−4.200 €, ancora lontana dal fido (−7.500 €).

**Proposta:** tenere la quota attuale durante l'anno (12%) e aggiungere lo svuotamento all'ultimo
turno, con un margine dal fido. Una curva leggera può servire come rete, nelle partite in cui la cassa
è bassa alla fine.

## Come leggere i numeri

- **Ipotesi principale:** cambiare il sociale sposta solo la cassa. Membri, energia e offerte restano
  quelli giocati. Durante l'anno non è del tutto vero, perché con meno cassa la strategia fa meno offerte.
  All'ultimo turno invece l'effetto è trascurabile: chi entrerebbe dopo non porta più niente.
- **Cassa minima** è misurata al momento della decisione. Nell'ultimo turno, dopo la decisione e prima
  del conguaglio, ci sono ancora i flussi del turno. Nella Manche 1 l'ultimo turno ha avuto un netto di
  circa −1.300 € (senza il sociale), quindi la cassa sarebbe scesa a circa −4.800 €: ancora 2.700 €
  dal fido.
- **Δ punti stimato:** variazione del totale dovuta a sociale (25%) ed economico (40%). Si basa su
  quanto costa un punto, stimato in modo grezzo confrontando la sandbox (sociale 415 € → 0,07) con la
  prova (7.550 € → 3,04). Viene circa 2.000-4.000 € per un punto sociale e almeno 10.000 € per un
  punto economico. Sono mondi diversi con bot diversi, quindi va presa come ordine di grandezza. Il
  segno però resta positivo anche nel caso peggiore.
- **Rischio da verificare:** diamo per scontato che l'insolvenza sia valutata dopo il conguaglio di
  fine anno. Il README non lo dice in modo esplicito. Per questo il margine dal fido è ampio (4.000 €).

## Un errore trovato nel frattempo

Quando la CER è in debito, l'arena mette la cassa negativa in `cash_cents` **e** lo stesso importo in
`debt_cents` (per esempio −3.524 € e 3.524 € nella prova, turno 4). Cruscotto, resoconto e
`sicurezza.disponibile()` calcolano "cassa − debito" e quindi contano il debito due volte. Nella prova
la cassa minima vera è −3.524 €, non −7.049 €. Per la strategia l'effetto è prudente, perché in debito
pensa di avere meno budget, ma va corretto.

## Prossimi passi

1. Avere il punteggio della Manche 1 per voce, per stimare meglio quanto vale un euro nel sociale.
2. Decidere con Leonardo se aggiungere lo svuotamento finale in `strategia.sociale()`.
3. Correggere il doppio conteggio del debito.
"""


def main() -> None:
    righe = ["# Curva per il fondo sociale: prova sulle partite registrate", "",
             "Prova in locale, senza arena. Per ogni partita rigiochiamo la **cassa** turno per turno "
             "con regole diverse per il fondo sociale e guardiamo quanto avremmo versato, quanto sarebbe "
             "rimasto in cassa e quanto vicino al fido saremmo arrivati.", ""]
    for mid, fine in PARTITE.items():
        ms, turni = carica(mid)
        giorni = float(ms.get("tick_days") or 15)
        base = simula(turni, fine, regola_attuale, giorni)
        righe += [f"## {fine['nome']} (`{mid}`)", "",
                  f"{len(turni)} turni da {giorni:.0f} giorni · incentivo dell'anno {eur(fine['incentivo'])} € · "
                  f"conguaglio a fine anno {eur(fine['conguaglio'])} €", "",
                  "| Regola | Sociale versato | % incentivo | Cassa finale | Cassa minima (turno) | Δ punti stimato |",
                  "|---|---|---|---|---|---|"]
        for nome, regola in REGOLE.items():
            r = simula(turni, fine, regola, giorni)
            lo, hi = delta_punti(r["sociale"] - base["sociale"], r["cassa_finale"] - base["cassa_finale"])
            dp = "–" if nome == "Come giocato" else f"da {lo:+.2f} a {hi:+.2f}".replace(".", ",")
            avviso = " ⚠" if r["cassa_min"] < -FIDO + 1500 else ""
            righe.append(f"| {nome} | {eur(r['sociale'])} € | {pct(r['quota'])} | {eur(r['cassa_finale'])} € | "
                         f"{eur(r['cassa_min'])} € (t{r['turno_min']}){avviso} | {dp} |")
            if r["rifiutato"] > 1:
                righe.append(f"| ↳ versamenti che non sarebbero passati (oltre il fido) | {eur(r['rifiutato'])} € | | | | |")
        righe.append("")
    righe += NOTE.splitlines()
    (QUI / "report_curva_sociale.md").write_text("\n".join(righe) + "\n")
    print("\n".join(righe))


if __name__ == "__main__":
    main()
