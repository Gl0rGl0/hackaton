"""Pacchetto D: presa delle aziende, furto mirato con soglia di convenienza e offerte sul valore in avanti.

Regole (piano, sezioni 3, 4 e 8-D):
- Prima il listino, poi il bonus. Per ogni candidato in un'altra CER si confronta il valore del nostro listino
  (più la permanenza) con quello della sua CER sul suo profilo: se vale meno, l'offerta non parte (0 su 28
  accettate nella manche 1); per le aziende serve almeno SOGLIA_VANTAGGIO volte (1,2).
- Accettazione per tipo, provenienza e fascia di bonus (tabelle del piano), più alta se la CER di origine ha
  fiducia bassa o ha appena tagliato il listino.
- Soglia di convenienza per noi: premi + permanenza + bonus nel resto dell'anno entro QUOTA_MAX_AL_MEMBRO (65%)
  dell'incentivo che il membro porta (valore.in_avanti).
- Bonus per valore: industrie al massimo, PMI e produttori min(bonus_max, max(100, 0,15 × margine)), famiglie
  20 €. Un bonus non supera mai metà del margine in avanti (conta a fine partita).
- Tutti gli slot quando c'è margine, in ordine di margine atteso, dentro il budget. Il costo nel budget è
  l'effetto sulla cassa dei prossimi due saldi: due rate del bonus (un terzo al mese) meno la quota d'ingresso.
- Semaforo di cassa: giallo solo offerte che rientrano entro due saldi o si pagano da sole; arancione e rosso
  solo offerte che si pagano da sole (bonus entro la quota d'ingresso).
Nessun testo libero (nota, avvisi, motivo) viene letto. Mai eccezioni: in caso di errore nessuna offerta.
"""
from __future__ import annotations

import logging
import math
from datetime import date

import valore
from sicurezza import CATEGORIE, FASCE, _d, _l, numero

log = logging.getLogger("offerte")

# accettazione misurata nella manche 1 (piano, tabelle del pacchetto D)
P_LIBERO = {"famiglia_consumatrice": 0.83, "famiglia_prosumer": 0.75, "pmi_consumatrice": 0.75,
            "pmi_prosumer": 0.57, "piccola_industria": 0.50, "produttore_immissione_totale": 0.93}
P_LIBERO_ALTRO = 0.75
P_FAMIGLIA_ALTRA_CER = 0.26
FASCE_BONUS = ((40.0, 0.41), (100.0, 0.53), (200.0, 0.75), (float("inf"), 0.87))  # aziende di altre CER
FIDUCIA_CRISI, FIDUCIA_BASSA = 0.30, 0.35
TAGLIO_LISTINO = 0.25           # calo del valore del listino di una CER negli ultimi due turni
P_MAX = 0.95
BONUS_RIF_AZIENDE = 100.0       # PMI e produttori: bonus di riferimento 100-150 €
QUOTA_BONUS_MARGINE = 0.15
BONUS_MIN_AZIENDE = 50.0
BONUS_FAMIGLIA = 20.0
BONUS_MIN_FAMIGLIA = 5.0
BONUS_SU_MARGINE_MAX = 0.5      # un bonus non supera metà del margine in avanti
SPINTA_PIANO_B = 1.3
PRUDENZA_COSTO = 0.2            # il costo nel budget usa p + 0,2 per le rate (prudenza)
KWP_SCONTO = 0.8                # i kWp dichiarati sono gonfiati come nel codice della manche 1
INDUSTRIA = "piccola_industria"
DECADIMENTO_TIPO = 0.95

_locale: dict = {}  # memoria se ctx non porta "stato"


def _gruppo(tipo: str) -> str:
    if tipo.startswith("famiglia"):
        return "famiglia"
    return "industria" if tipo == INDUSTRIA else "azienda"


def _data(x) -> date | None:
    try:
        return date.fromisoformat(str(x)[:10])
    except (TypeError, ValueError):
        return None


def _lim(obs: dict, ctx: dict, chiave: str, default):
    v = _d(ctx.get("limiti")).get(chiave)
    if v is None:
        v = _d(obs.get("limits")).get(chiave)
    return default if v is None else v


def _stato(ctx: dict) -> dict:
    s = ctx.get("stato")
    return s if isinstance(s, dict) else _locale


def p_fascia_bonus(bonus: float) -> float:
    for soglia, p in FASCE_BONUS:
        if bonus < soglia:
            return p
    return FASCE_BONUS[-1][1]


def accettazione(tipo: str, libero: bool, bonus: float, rapporto: float, soglia: float,
                 fiducia_origine: float | None = None, taglio_origine: bool = False,
                 rapporto_migliore: float | None = None) -> float:
    """Probabilità che il candidato accetti. rapporto = nostro valore / valore della sua CER (in un'altra CER);
    rapporto_migliore = nostro valore / miglior concorrente (per i liberi)."""
    g = _gruppo(tipo)
    if libero:
        base = P_LIBERO.get(tipo, P_LIBERO_ALTRO)
        rif = BONUS_FAMIGLIA if g == "famiglia" else 150.0
        p = base * (0.85 + 0.15 * min(1.0, max(bonus, 0.0) / rif))
        if rapporto_migliore is not None and rapporto_migliore < 1.0:
            p *= 0.7
        return min(p, P_MAX)
    if rapporto < 1.0:
        return 0.0  # prima il listino: col nostro che vale meno non è mai stata accettata un'offerta
    if g == "famiglia":
        p = P_FAMIGLIA_ALTRA_CER * (1.0 if rapporto >= soglia else 0.6)
    else:
        if rapporto < soglia:
            return 0.0
        p = p_fascia_bonus(bonus)
    if fiducia_origine is not None and fiducia_origine < FIDUCIA_CRISI:
        p = max(p, 0.9)          # da CER con fiducia sotto 0,30: 7 industrie accettate su 7
    elif (fiducia_origine is not None and fiducia_origine < FIDUCIA_BASSA) or taglio_origine:
        p = p + (1 - p) * 0.5
    return min(p, P_MAX)


def _kwh_candidato(c: dict, a, solare: list[float], profili: dict) -> tuple[list[float], list[float]]:
    """kWh immessi e prelevati nel turno, per fascia, stimati dalle dichiarazioni (sconto per tipo)."""
    import strategia
    tipo = c["tipo"]
    produttore = tipo in strategia.PRODUTTORI and c["kwp"] > 0
    imm = [0.0] * FASCE
    if produttore:
        kwp = c["kwp"] * KWP_SCONTO
        fr = strategia.FRAZIONE_IMMESSA.get(tipo, 0.6)
        imm = [kwp * solare[f] * strategia.PR_FOTOVOLTAICO * fr for f in range(FASCE)]
    sconto = valore.SCONTO_DICHIARAZIONI.get(tipo, 0.8)
    consumo = c["consumo_kwh"] * sconto * a.giorni / 365
    forma = profili.get(tipo, strategia.PROFILO_CONSUMO)
    pre = [consumo * forma[f] * (0.6 if produttore else 1.0) for f in range(FASCE)]
    return imm, pre


def _rif_listino(lst: dict) -> float:
    """Valore di un listino per un profilo di riferimento (impresa e famiglia, consumo e immissione piatti):
    serve solo a riconoscere i tagli di una CER da un turno all'altro."""
    return sum(lst[c][k][f] for c in CATEGORIE for k in ("immissione", "prelievo") for f in range(FASCE))


def _tagli(conc: dict, tick: int, stato: dict) -> set[str]:
    """CER che negli ultimi due turni hanno tagliato il valore del listino di oltre TAGLIO_LISTINO."""
    mem = stato.setdefault("D_rif_listini", {})
    out = set()
    for cid, (lst, _) in conc.items():
        storico = mem.setdefault(cid, {})
        v = _rif_listino(lst)
        prima = [x for t, x in storico.items() if tick - 2 <= int(t) < tick]
        if prima and max(prima) > 1e-9 and v < (1 - TAGLIO_LISTINO) * max(prima):
            out.add(cid)
        storico[str(tick)] = v
        for t in [t for t in storico if int(t) < tick - 3]:
            del storico[t]
    return out


def scegli(a, obs: dict, membri: list, listino: dict, par: dict, budget: float, ctx: dict) -> tuple[list, dict]:
    """Come strategia.scegli_offerte, ma sul valore in avanti con soglia di vantaggio e tetto al membro.
    Ritorna (offerte [{"candidate_id", "bonus_eur"}], info)."""
    try:
        return _scegli(a, obs, membri, listino, par, budget, ctx if isinstance(ctx, dict) else {})
    except Exception as e:  # noqa: BLE001  (un errore qui non deve far perdere il turno)
        log.exception("offerte.scegli fallito")
        return [], {"errore": repr(e)[:200]}


def _scegli(a, obs, membri, listino, par, budget, ctx) -> tuple[list, dict]:
    import strategia
    if a is None or not isinstance(listino, dict) or not isinstance(par, dict):
        return [], {"errore": "dati mancanti"}
    cfg = strategia._cfg(ctx)
    obs = _d(obs)
    tick = int(numero(obs.get("tick")))
    inizio = _data(obs.get("tick_start")) or date.min
    nostro_id = _d(obs.get("cer")).get("id")
    vctx = {"match_start": ctx.get("match_start"), "tick_start": str(obs.get("tick_start") or "")[:10],
            "tick": tick, "n_ticks": obs.get("n_ticks"), "tariffa": getattr(a, "tariffa", None)}
    fine = valore.fine_partita(vctx, inizio if inizio != date.min else None) or _data(obs.get("tick_end"))
    giorni_rimasti = max(((fine - inizio).days + 1) if fine and inizio != date.min else a.giorni, 1.0)
    mesi_rimasti = giorni_rimasti / 30.4
    mesi_turno = a.giorni / 30.4
    saldi_due = min(2.0, max(1.0, mesi_rimasti))   # rate del bonus pagate nei prossimi due saldi

    solare = strategia._solare_fasce(obs)
    if sum(solare) <= 0:
        solare = [x * a.giorni for x in a.kwh_per_kwp_f]
    profili = strategia._profili_tipo(a, membri)
    conc = {i: (l, p) for i, l, p in strategia._listini_concorrenti(obs, nostro_id)}
    fiducia = {}
    for x in _l(_d(obs.get("market")).get("cers")):
        x = _d(x)
        if isinstance(x.get("id"), str) and "fiducia" in x:
            fiducia[x["id"]] = numero(x.get("fiducia"), 0, 1, 0.5)
    stato = _stato(ctx)
    tagli = _tagli(conc, tick, stato)

    soglia = cfg.SOGLIA_VANTAGGIO
    quota_ingresso = cfg.QUOTA_INGRESSO_EUR
    perm = numero(par.get("permanenza_eur_mese"), 0, 50)
    bonus_max = numero(_lim(obs, ctx, "bonus_max_eur", 0.0))
    max_n = int(numero(_lim(obs, ctx, "max_offerte", 0)))
    piano_b = [x for x in _l(_d(ctx.get("segnali")).get("piano_b")) if isinstance(x, str)]
    livello = _d(ctx.get("semaforo")).get("livello")
    if "prudenza" in piano_b:
        budget = budget * 0.5
    budget = max(0.0, numero(budget))
    registro = _d(ctx.get("registro"))
    gia = {m["id"] for m in a.membri}

    cand = strategia.candidati_puliti(obs)
    if getattr(_d(ctx).get("cfg") if isinstance(ctx, dict) else None, "USA_ANTITRAPPOLA", False):
        import sicurezza
        _tr = sicurezza.candidati_trappola(obs)
        cand = [c for c in cand if c["id"] not in _tr]
    aperto = bool(_d(ctx.get("apertura")).get("aperto")) or any(c["cer_attuale"] for c in cand)
    fase = ctx.get("fase") or ("preparazione" if not aperto else None)

    voci, esclusi = [], {}
    scartati = {"membri": 0, "bloccati": 0, "altre_cer": 0, "listino_sotto": 0, "soglia_vantaggio": 0,
                "oltre_tetto": 0, "senza_margine": 0, "semaforo": 0}
    def scarta(motivo: str, c: dict) -> None:
        scartati[motivo] += 1
        if _gruppo(c["tipo"]) != "famiglia":
            esclusi[c["id"]] = motivo

    for c in cand:
        cid, tipo, cat = c["id"], c["tipo"], c["categoria"]
        if cid in gia or c["cer_attuale"] == nostro_id:
            scarta("membri", c)
            continue
        libero_dal = _data(c["libero_dal"])
        if libero_dal and inizio != date.min and libero_dal > inizio:   # ancora vincolato: non contattabile
            scarta("bloccati", c)
            continue
        libero = not c["cer_attuale"]
        if not libero and not par.get("altre_cer", True):
            scarta("altre_cer", c)
            continue
        g = _gruppo(tipo)
        imm, pre = _kwh_candidato(c, a, solare, profili)
        premio_turno = strategia._valore_listino(listino, cat, imm, pre)
        v_nostro = premio_turno + perm * mesi_turno
        valori_conc = {i: strategia._valore_listino(l, cat, imm, pre) + p[cat] * mesi_turno
                       for i, (l, p) in conc.items()}
        v_migliore = max(valori_conc.values(), default=0.0)
        fid, taglio, rapporto, r_migliore = None, False, 1.0, None
        if libero:
            r_migliore = v_nostro / v_migliore if v_migliore > 1e-9 else (2.0 if v_nostro > 0 else 1.0)
        else:
            origine = c["cer_attuale"]
            v_lui = valori_conc.get(origine, v_migliore)   # CER sconosciuta: si confronta col miglior concorrente
            rapporto = v_nostro / v_lui if v_lui > 1e-9 else (10.0 if v_nostro > 1e-9 else 1.0)
            fid, taglio = fiducia.get(origine), origine in tagli
            if rapporto < 1.0:
                scarta("listino_sotto", c)
                continue
            if g != "famiglia" and rapporto < soglia:
                scarta("soglia_vantaggio", c)
                continue

        prof = {"tipo": tipo, "kwp": c["kwp"], "consumo_kwh": c["consumo_kwh"],
                "batteria_kwh": c["batteria_kwh"], "dal": vctx["tick_start"]}
        inc = valore.in_avanti(prof, vctx)["incentivo_eur"]
        # premi nel resto della partita: prelievo costante, immissione che segue il sole delle stagioni
        premio_imm = sum(listino[cat]["immissione"][f] * imm[f] for f in range(FASCE))
        premio_resto = ((premio_turno - premio_imm) * giorni_rimasti / max(a.giorni, 1.0)
                        + premio_imm * valore.sole_resto(inizio, fine, a.giorni))
        perm_resto = perm * mesi_rimasti
        gestione_resto = cfg.GESTIONE_MEMBRO_MESE * mesi_rimasti
        tetto = cfg.QUOTA_MAX_AL_MEMBRO * inc
        spazio = tetto - premio_resto - perm_resto
        margine_lordo = inc - premio_resto - perm_resto - gestione_resto + quota_ingresso

        if g == "famiglia":
            bonus, minimo = min(BONUS_FAMIGLIA, bonus_max), min(BONUS_MIN_FAMIGLIA, bonus_max)
        elif g == "industria" or "rilancio" in piano_b:
            bonus, minimo = bonus_max, min(BONUS_MIN_AZIENDE, bonus_max)
        else:
            bonus = min(bonus_max, max(BONUS_RIF_AZIENDE, QUOTA_BONUS_MARGINE * margine_lordo))
            minimo = min(BONUS_MIN_AZIENDE, bonus_max)
        bonus = min(bonus, spazio)                                # soglia di convenienza (65%)
        if g != "famiglia":
            bonus = min(bonus, BONUS_SU_MARGINE_MAX * margine_lordo)  # rientra nel resto della partita
        bonus = math.floor(bonus * 100 + 1e-6) / 100                # al centesimo, per difetto
        if bonus < minimo or bonus <= 0:
            scarta("oltre_tetto" if spazio < minimo else "senza_margine", c)
            continue
        margine = margine_lordo - bonus
        if margine <= 0:
            scarta("senza_margine", c)
            continue

        p = accettazione(tipo, libero, bonus, rapporto, soglia, fid, taglio, r_migliore)
        if p <= 0:
            scarta("listino_sotto", c)
            continue
        rate_due = bonus * saldi_due / 3.0
        effetto_cassa = rate_due - quota_ingresso                 # se accetta: due rate meno la quota d'ingresso
        if livello in ("arancione", "rosso") and bonus > quota_ingresso:
            scarta("semaforo", c)
            continue
        if livello == "giallo" and effetto_cassa > 0:
            # rientra entro due saldi? acconto del suo incentivo nei prossimi due mesi meno i suoi premi
            per = valore.in_avanti(dict(prof), vctx)["per_periodo"]
            n2 = max(1, int(round(61 / max(a.giorni, 1.0))))
            rientro = cfg.QUOTA_ACCONTO * sum(per[:n2]) - premio_turno * n2
            if effetto_cassa > rientro:
                scarta("semaforo", c)
                continue
        costo = max(0.01, rate_due * min(1.0, p + PRUDENZA_COSTO) - quota_ingresso * p)

        peso = 1.0
        crisi = (fid is not None and fid < FIDUCIA_BASSA) or taglio
        if "seconda_finestra" in piano_b:
            visto = _d(registro.get(cid))
            if crisi or _l(visto.get("offerte")) or visto.get("cer") == nostro_id:
                peso *= SPINTA_PIANO_B
        if "cambio_mix" in piano_b and tipo in ("pmi_consumatrice", "famiglia_consumatrice"):
            peso *= SPINTA_PIANO_B
        voci.append({"id": cid, "tipo": tipo, "bonus": bonus, "p": round(p, 3), "costo": round(costo, 2),
                     "valore": p * margine * peso, "margine": round(margine, 1), "inc": round(inc, 1),
                     "rapporto": round(min(rapporto, 99.0), 2), "da": c["cer_attuale"],
                     "quota_al_membro": round((premio_resto + perm_resto + bonus) / inc, 3) if inc > 0 else None})

    # tutti gli slot, in ordine di margine atteso, dentro il budget (effetto sui prossimi due saldi)
    # rendimenti decrescenti dentro lo stesso tipo (DECADIMENTO_TIPO per ogni offerta dello stesso tipo già scelta)
    voci.sort(key=lambda v: (-v["valore"], v["id"]))
    scelti, spesa, per_tipo_n = [], 0.0, {}
    resto = [v for v in voci if v["valore"] > 0]
    while resto and len(scelti) < max_n:
        resto = [v for v in resto if spesa + v["costo"] <= budget + 1e-9]
        if not resto:
            break
        v = max(resto, key=lambda x: (x["valore"] * DECADIMENTO_TIPO ** per_tipo_n.get(x["tipo"], 0), x["id"]))
        resto.remove(v)
        scelti.append(v)
        spesa += v["costo"]
        per_tipo_n[v["tipo"]] = per_tipo_n.get(v["tipo"], 0) + 1

    offerte = [{"candidate_id": v["id"], "bonus_eur": v["bonus"]} for v in scelti]
    per_tipo: dict = {}
    for v in scelti:
        t = per_tipo.setdefault(v["tipo"], {"n": 0, "attese": 0.0})
        t["n"] += 1
        t["attese"] = round(t["attese"] + v["p"], 2)
    mem = stato.setdefault("D_offerte", {})
    mem[str(tick)] = {v["id"]: {"tipo": v["tipo"], "bonus": v["bonus"], "p": v["p"], "da": v["da"]} for v in scelti}
    for t in [t for t in mem if int(t) < tick - 4]:
        del mem[t]
    info = {"metodo": "margine_atteso", "fase": fase, "aperto": aperto, "valutati": len(voci),
            "scartati": scartati, "budget": round(budget, 2), "spesa_due_saldi": round(spesa, 2),
            "bonus_nominale": round(sum(v["bonus"] for v in scelti), 2),
            "accettazione_attesa": round(sum(v["p"] for v in scelti), 2), "per_tipo": per_tipo,
            "cer_tagli": sorted(tagli), "scelti": scelti, "esclusi_aziende": esclusi}
    return offerte, info
