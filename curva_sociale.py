"""Simula regole diverse per il fondo sociale sulle partite registrate e scrive report_curva_sociale.md.

    .venv/bin/python curva_sociale.py

Ipotesi: cambiare il sociale sposta solo la cassa (membri, energia e offerte restano quelli giocati).
Per questo i risultati sono una stima: con meno cassa la strategia avrebbe fatto meno offerte.
In debito l'arena mette la cassa negativa e lo stesso importo in debt_cents: qui si usa solo cash_cents.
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
        turni.append({"t": o["tick"], "cassa": o["cer"]["cash_cents"] / 100,
                      "inc": o["cer"]["year_to_date"].get("incentivo_maturato", 0.0), "soc": d["sociale_eur"]})
    return ms, turni


# ------------------------------------------------------------------ regole: (turno, n turni, stato) -> € da versare

def come_giocato(t, n, s):
    return s["soc_giocato"]


def _minimo(s) -> float:
    return max(0.0, MINIMO_LEGALE * s["inc"] - s["versato"])


def _spazio(s, margine: float) -> float:
    """Cassa che si può versare restando a `margine` € dal fido, contando un turno precedente negativo."""
    return s["cassa"] + FIDO - margine - max(0.0, -s["netto_prec"])


def svuota(margine: float, ultimi: int = 1):
    """Come giocato; negli ultimi `ultimi` turni si versa la cassa fino a `margine` € dal fido, divisa sui turni rimasti."""
    def r(t, n, s):
        rimasti = n - t
        if rimasti > ultimi:
            return s["soc_giocato"]
        return max(s["soc_giocato"], _minimo(s), _spazio(s, margine) / rimasti)
    return r


def curva(q0: float, q1: float, margine_fine: float | None = None, riserva: float = 3000.0):
    """Quota dell'incentivo da q0 a q1 durante l'anno, a rate e solo se la cassa lo permette;
    con margine_fine, all'ultimo turno si svuota la cassa fino a quel margine dal fido."""
    def r(t, n, s):
        if margine_fine is not None and t == n - 1:
            return max(_minimo(s), _spazio(s, margine_fine))
        q = q0 + (q1 - q0) * t / max(n - 1, 1)
        ritardo = max(0.0, q * s["inc"] - s["versato"])
        disponibile = max(0.0, s["cassa"] + FIDO - 1500 - riserva)
        return max(_minimo(s), min(0.5 * ritardo, 0.2 * disponibile))
    return r


GRUPPI = {
    "1. Svuotare all'ultimo turno: quanto margine tenere dal fido": {
        "Come giocato": come_giocato,
        "Svuoto, margine 6.000 €": svuota(6000),
        "Svuoto, margine 4.000 €": svuota(4000),
        "Svuoto, margine 2.000 €": svuota(2000),
    },
    "2. Quando svuotare: ultimo turno o ultimi turni (margine 4.000 €)": {
        "Solo l'ultimo turno": svuota(4000, 1),
        "Diviso sugli ultimi 2 turni": svuota(4000, 2),
        "Diviso sugli ultimi 3 turni": svuota(4000, 3),
    },
    "3. Curve durante l'anno, senza svuotare": {
        "Come giocato": come_giocato,
        "Fissa 12%": curva(0.12, 0.12),
        "Curva 10% → 16%": curva(0.10, 0.16),
        "Curva 12% → 20%": curva(0.12, 0.20),
    },
}
STRESS = (0, 5_000, 10_000)   # € in meno nell'ultimo turno rispetto a quanto successo (es. maltempo)


def simula(turni: list[dict], fine: dict, regola, giorni: float, stress: float = 0.0) -> dict:
    n = len(turni)
    extra_cum, versato, interessi, rifiutato = 0.0, 0.0, 0.0, 0.0
    cassa_min = float("inf")
    for i, r in enumerate(turni):
        cassa = r["cassa"] - extra_cum - interessi
        netto_prec = (r["cassa"] - turni[i - 1]["cassa"] + turni[i - 1]["soc"]) if i else 0.0
        s = {"cassa": cassa, "inc": r["inc"], "versato": versato, "soc_giocato": r["soc"], "netto_prec": netto_prec}
        voglio = regola(r["t"], n, s)
        paga = max(0.0, min(voglio, cassa + FIDO))  # oltre il fido il versamento non passa
        rifiutato += voglio - paga
        cassa_min = min(cassa_min, cassa - paga)
        versato += paga
        extra_cum += paga - r["soc"]
        debito_vero, debito_sim = max(0.0, -r["cassa"]), max(0.0, -(cassa - paga + r["soc"]))
        interessi += INTERESSE_GIORNO * giorni * max(0.0, debito_sim - debito_vero)
    # ultimo turno dopo la decisione, prima del conguaglio: flussi reali senza il sociale, meno lo stress
    netto_ultimo = fine["cassa_finale"] - fine["conguaglio"] - turni[-1]["cassa"] + turni[-1]["soc"]
    prima_conguaglio = turni[-1]["cassa"] - extra_cum - interessi - turni[-1]["soc"] + netto_ultimo - stress
    sociale = fine["sociale"] + extra_cum
    return {"sociale": sociale, "quota": sociale / fine["incentivo"],
            "cassa_finale": fine["cassa_finale"] - extra_cum - interessi - stress,
            "cassa_min": min(cassa_min, prima_conguaglio), "prima_conguaglio": prima_conguaglio,
            "rifiutato": rifiutato}


def delta_punti(d_soc: float, d_cassa: float) -> tuple[float, float]:
    """Variazione del totale (sociale 25%, economico 40%): caso peggiore e migliore."""
    peggio = 0.25 * d_soc / EURO_PER_PUNTO_SOCIALE[1] + 0.4 * d_cassa / EURO_PER_PUNTO_ECONOMICO[0]
    meglio = 0.25 * d_soc / EURO_PER_PUNTO_SOCIALE[0] + 0.4 * d_cassa / EURO_PER_PUNTO_ECONOMICO[1]
    return peggio, meglio


def pct(x: float) -> str:
    return f"{100 * x:.1f}%".replace(".", ",")


def eur(x: float) -> str:
    return f"{x:,.0f}".replace(",", ".")


def riga(nome: str, r: dict, base: dict) -> str:
    lo, hi = delta_punti(r["sociale"] - base["sociale"], r["cassa_finale"] - base["cassa_finale"])
    dp = "–" if abs(r["sociale"] - base["sociale"]) < 1 else f"{lo:+.2f} / {hi:+.2f}".replace(".", ",")
    avviso = " ⚠" if r["cassa_min"] < -FIDO + 1500 else ""
    out = (f"| {nome} | {eur(r['sociale'])} € | {pct(r['quota'])} | {eur(r['cassa_finale'])} € | "
           f"{eur(r['cassa_min'])} €{avviso} | {dp} |")
    if r["rifiutato"] > 1:
        out += f"\n| ↳ non sarebbero passati (oltre il fido) | {eur(r['rifiutato'])} € | | | | |"
    return out


TESTA = ["| Regola | Sociale | % incentivo | Cassa finale | Cassa minima | Δ punti (peggio / meglio) |",
         "|---|---|---|---|---|---|"]


def main() -> None:
    righe = ["# Fondo sociale: prove sulle partite registrate", "",
             "Prove in locale, senza arena. Per ogni partita rigiochiamo la **cassa** turno per turno con regole "
             "diverse per il fondo sociale. **Cassa minima** è il punto più basso, compreso l'ultimo turno prima "
             "del conguaglio; ⚠ vuol dire a meno di 1.500 € dal fido.", ""]
    dati = {mid: carica(mid) for mid in PARTITE}
    for titolo, regole in GRUPPI.items():
        righe += [f"## {titolo}", ""]
        for mid, fine in PARTITE.items():
            ms, turni = dati[mid]
            giorni = float(ms.get("tick_days") or 15)
            base = simula(turni, fine, come_giocato, giorni)
            righe += [f"**{fine['nome']}**", ""] + TESTA
            righe += [riga(nome, simula(turni, fine, regola, giorni), base) for nome, regola in regole.items()]
            righe.append("")

    righe += ["## 4. Stress: l'ultimo turno va peggio del previsto", "",
              "Stessa regola (svuoto all'ultimo turno, margine 4.000 €), ma nell'ultimo turno entrano X € in meno "
              "di quanto è successo davvero, per esempio per maltempo. Conta la cassa prima del conguaglio: se "
              "va oltre il fido, i pagamenti di quel turno non passano.", "",
              "| Partita | Ultimo turno | Cassa prima del conguaglio: come giocato | con svuotamento | Margine dal fido |",
              "|---|---|---|---|---|"]
    for mid, fine in PARTITE.items():
        ms, turni = dati[mid]
        giorni = float(ms.get("tick_days") or 15)
        for x in STRESS:
            a = simula(turni, fine, come_giocato, giorni, x)
            b = simula(turni, fine, svuota(4000), giorni, x)
            m = b["prima_conguaglio"] + FIDO
            righe.append(f"| {fine['nome']} | −{eur(x)} € | {eur(a['prima_conguaglio'])} € | "
                         f"{eur(b['prima_conguaglio'])} € | {eur(m)} €{' ⚠' if m < 1500 else ''} |")
    righe.append("")
    righe += NOTE.splitlines()
    (QUI / "report_curva_sociale.md").write_text("\n".join(righe) + "\n")
    print("\n".join(righe))


NOTE = """## Cosa ne ricaviamo

**Il margine giusto è circa 4.000 € dal fido.** Nella Manche 1 svuotare con 4.000 € di margine porta il
sociale dal 12% al 16% dell'incentivo (+9.000 €) e la cassa scende al massimo a −4.845 €, compreso
l'ultimo turno: 2.655 € dal fido. Con 2.000 € di margine si guadagnano altri 2.000 € di sociale, ma si
arriva a 640 € dal fido: troppo poco. Con 6.000 € è più prudente e rende un po' meno.

**Meglio dividere lo svuotamento sugli ultimi 3 turni.** Nella Manche 1 il totale non cambia, perché a
decidere è la cassa di fine anno. Nella prova invece la cassa era alta tre turni prima della fine e poi è
scesa: dividendo si versa quando i soldi ci sono (10.100 € invece di 8.000 €). Non costa niente in più.

**Le curve durante l'anno aiutano, ma meno.** Senza svuotamento, una curva 10% → 16% porta la Manche 1
dal 12% al 14,3% (+5.100 €), con la cassa che scende al massimo a −1.000 €. Con lo svuotamento invece il
totale lo decide la cassa finale, e la curva non aggiunge niente.

**Il rischio dell'ultimo turno è piccolo.** L'ultimo turno è a dicembre e porta poco incentivo: circa
800 € nella Manche 1, circa 2.700 € nella prova. Anche un maltempo che lo azzerasse toglierebbe al massimo
l'80% di quella cifra, quindi qualche centinaio di euro, ben dentro i 4.000 € di margine. Gli stress da
5.000 e 10.000 € della tabella 4 sono casi estremi, messi per vedere dove si rompe: in quei casi la cassa
andrebbe oltre il fido prima del conguaglio.

**Proposta per `strategia.sociale()`:**
1. durante l'anno resta il 12% di oggi;
2. negli ultimi 3 turni si versa in più la cassa che supera il margine di 4.000 € dal fido, divisa sui
   turni rimasti;
3. il margine si alza se le previsioni dell'ultimo turno annunciano eventi negativi.

## Come leggere i numeri

- **Ipotesi principale:** cambiare il sociale sposta solo la cassa. Membri, energia e offerte restano
  quelli giocati. Negli ultimi turni è un'ipotesi ragionevole, perché chi entrerebbe dopo non porta quasi
  niente. Durante l'anno lo è meno.
- **Δ punti:** variazione del totale dovuta a sociale (25%) ed economico (40%). Si basa su una stima grezza
  di quanto costa un punto: 2.000-4.000 € per un punto sociale e almeno 10.000 € per un punto economico,
  dal confronto tra sandbox e prova, che sono mondi diversi. È un ordine di grandezza, ma il segno resta
  positivo anche nel caso peggiore.
- **Da verificare:** diamo per scontato che l'insolvenza sia valutata dopo il conguaglio di fine anno.
  Il README non lo dice in modo esplicito: per questo il margine resta ampio.
- **Debito:** qui la cassa è letta solo da `cash_cents`. Il debito è già dentro (vedi la PR sul debito
  contato due volte).
"""

if __name__ == "__main__":
    main()
