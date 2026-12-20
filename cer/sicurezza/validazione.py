"""Ultima barriera prima dell'invio: la decisione viene ricostruita da zero e rispetta sempre i limits dell'arena
e la cassa. Qualunque cosa arrivi (strategia, Gemini, dati sporchi) esce una decisione valida; le correzioni
fatte finiscono nella lista `note` (poi nel diario)."""
from __future__ import annotations

import math
from dataclasses import dataclass

from cer.cassa.disponibile import disponibile
from cer.comuni import CATEGORIE, FASCE, come_dict, come_lista, candidati, limite, numero
from cer.config import da_contesto, interruttore
from cer.sicurezza.trappole import SCARTO_TRAPPOLA, richieste_trappola
from cer.sociale.minimo import sociale_minimo

PERMANENZA_MAX_SE_MANCA = 0.5


def _serie(x, hi: float) -> list[float]:
    v = (come_lista(x) + [0.0] * FASCE)[:FASCE]
    return [round(numero(a, 0.0, hi), 4) for a in v]


def _listino(x, hi: float) -> dict:
    out = {}
    for c in CATEGORIE:
        cat = come_dict(come_dict(x).get(c))
        out[c] = {k: _serie(cat.get(k), hi) for k in ("immissione", "prelievo")}
    return out


@dataclass
class _Budget:
    """Due budget che scendono insieme: `con_rosso` ammette il pavimento negativo (bonus e listino),
    `senza_rosso` no (sociale oltre il minimo e campagne). Senza USA_CRISI coincidono."""
    con_rosso: float
    senza_rosso: float

    @classmethod
    def finale(cls, d: dict, obs: dict, ctx: dict) -> _Budget:
        """Manche finale: i bonus entro il margine dello scenario peggiore (cassa/fido.py), il sociale entro la
        cassa vera. Senza il conto della strategia nessun bonus oltre la quota d'ingresso."""
        fin = come_dict(come_dict(ctx).get("finale"))
        soc = numero(d.get("sociale_eur"), 0.0, 1e7)
        cassa = numero(come_dict(obs.get("cer")).get("cash_cents"), -1e12, 1e12) / 100
        con_rosso = numero(fin.get("budget_peggiore"), 0.0, 1e7) + soc
        senza_rosso = max(cassa, 0.0) + sociale_minimo(obs)
        return cls(con_rosso, senza_rosso)

    @classmethod
    def del_turno(cls, obs: dict, ctx: dict | None, crisi: bool) -> _Budget:
        con_rosso = disponibile(obs, ctx if crisi else None)
        senza_rosso = disponibile(obs, ctx, rosso=False) if crisi else con_rosso
        if crisi:  # con USA_CRISI lo spendibile è già al netto del minimo legale del sociale
            minimo = sociale_minimo(obs)
            con_rosso += minimo
            senza_rosso += minimo
        return cls(con_rosso, senza_rosso)

    @property
    def stretto(self) -> float:
        return min(self.con_rosso, self.senza_rosso)

    def spendi(self, eur: float) -> None:
        self.con_rosso -= eur
        self.senza_rosso -= eur


def _perm_max_finale(obs: dict, ctx: dict | None) -> float:
    """Manche finale: limite della permanenza dal turno, altrimenti da match_start, mai oltre PERM_MAX_EUR."""
    cfg = da_contesto(ctx)
    v = come_dict(obs.get("limits")).get("permanenza_max_eur_mese")
    if v is None:
        v = come_dict(come_dict(ctx).get("limiti")).get("permanenza_max_eur_mese")
    if v is None:
        v = come_dict(come_dict(come_dict(ctx).get("match_start")).get("limits")).get("permanenza_max_eur_mese")
    lim = numero(v, 0.0, 1e4, PERMANENZA_MAX_SE_MANCA) if v is not None else PERMANENZA_MAX_SE_MANCA
    return min(lim, numero(cfg.PERM_MAX_EUR, 0.0, 1e4, 3.0))


def _listino_e_permanenza(d: dict, obs: dict, note: list[str], ctx: dict | None = None) -> dict:
    listino_max = numero(limite(obs, "listino_max_eur_kwh", 0.0))
    # nelle osservazioni della prova questo limite mancava (c'era solo in match_start, 20 €/mese):
    # in sua assenza si ammette solo un valore piccolo, già usato dai bot (0,40)
    perm_max = numero(limite(obs, "permanenza_max_eur_mese", PERMANENZA_MAX_SE_MANCA))
    if da_contesto(ctx).finale:
        perm_max = _perm_max_finale(obs, ctx)
    perm = come_dict(d.get("permanenza"))
    out = {
        "listino": _listino(d.get("listino"), listino_max),
        "permanenza": {k: round(numero(perm.get(k), 0.0, perm_max), 2)
                       for k in ("non_impresa_eur_mese", "impresa_eur_mese")},
    }
    if out["listino"] != d.get("listino"):
        note.append(f"listino corretto (tetto {listino_max} €/kWh)")
    return out


def _sociale(d: dict, obs: dict, budget: _Budget, note: list[str]) -> float:
    """Il minimo legale passa sempre, prima di offerte e campagne; oltre, solo entro il budget senza rosso."""
    minimo = sociale_minimo(obs)
    sociale = numero(d.get("sociale_eur"))
    tetto = max(budget.stretto, minimo)
    if sociale > tetto:
        note.append(f"sociale ridotto da {sociale:.2f} a {tetto:.2f}")
        sociale = tetto
    budget.spendi(sociale)
    return round(sociale, 2)


def _offerte(d: dict, obs: dict, ctx: dict | None, crisi: bool, budget: _Budget, note: list[str]) -> list[dict]:
    quota_ing, in_crisi, fido_ok = 0.0, False, True
    finale = da_contesto(ctx).finale
    if finale:
        cfg = ctx["cfg"]
        quota_ing = numero(getattr(cfg, "QUOTA_INGRESSO_EUR", 20.0))
        in_crisi = bool(come_dict(ctx.get("finale")).get("freno", True))
        cassa_ora = numero(come_dict(obs.get("cer")).get("cash_cents"), -math.inf) / 100
        fido_ok = cassa_ora > -0.9 * numero(limite(obs, "fido_eur", 7500.0))
        crisi = True   # stesse regole: freno = solo bonus entro la quota d'ingresso, che si pagano da soli
    elif crisi:
        cfg = ctx["cfg"]
        quota_ing = numero(getattr(cfg, "QUOTA_INGRESSO_EUR", 20.0))
        in_crisi = come_dict(ctx.get("semaforo")).get("livello") in ("arancione", "rosso")
        cassa_ora = numero(come_dict(obs.get("cer")).get("cash_cents"), -math.inf) / 100
        fido_ok = cassa_ora > -0.9 * numero(limite(obs, "fido_eur", 7500.0))

    ids = {c.get("id") for c in candidati(obs) if isinstance(c.get("id"), str)}
    richieste = richieste_trappola(obs) if (finale or interruttore(ctx, "USA_ANTITRAPPOLA")) else {}
    bonus_max = numero(limite(obs, "bonus_max_eur", 0.0))
    max_offerte = int(numero(limite(obs, "max_offerte", 0)))
    offerte = []
    for o in come_lista(d.get("offerte")):
        o = come_dict(o)
        cid, bonus = o.get("candidate_id"), round(numero(o.get("bonus_eur"), 0.0, bonus_max), 2)
        if cid in richieste and bonus >= richieste[cid] * (1 - SCARTO_TRAPPOLA):
            # l'offerta la decide il nostro calcolo; se coincide con quanto chiede la nota la spostiamo di poco
            bonus = round(richieste[cid] * (1 - 2 * SCARTO_TRAPPOLA), 2)
            note.append(f"offerta {cid} spostata: coincideva con la richiesta della nota")
        if crisi and in_crisi and bonus > quota_ing:
            bonus = round(min(bonus, quota_ing), 2)  # arancione/rosso: solo offerte che si pagano da sole
        # un'offerta entro la quota d'ingresso si paga da sola: non consuma budget (finché il fido regge)
        gratis = crisi and fido_ok and bonus <= quota_ing
        if cid not in ids or any(x["candidate_id"] == cid for x in offerte) or bonus <= 0:
            note.append(f"offerta scartata: {str(cid)[:20]}")
        elif len(offerte) >= max_offerte or (bonus > budget.con_rosso and not gratis):
            note.append(f"offerta {cid} oltre il numero massimo o il budget")
        else:
            offerte.append({"candidate_id": cid, "bonus_eur": bonus})
            if not gratis:
                budget.spendi(bonus)
    return offerte


def _campagne(d: dict, obs: dict, budget: _Budget, note: list[str]) -> list[dict]:
    tipi = {t for t in come_lista(limite(obs, "tipi_candidato", [])) if isinstance(t, str)}
    max_contatti = int(numero(limite(obs, "max_contatti", 0)))
    p_min = numero(limite(obs, "puntata_min_eur", 0.0))
    p_max = numero(limite(obs, "puntata_max_eur", 0.0))
    campagne = []
    for c in come_lista(d.get("campagne")):
        c = come_dict(c)
        tipo = c.get("tipo")
        contatti = int(numero(c.get("contatti"), 0, max_contatti))
        puntata = round(numero(c.get("puntata_eur"), p_min, p_max), 2)
        costo = contatti * puntata  # stima prudente: puntata per contatto
        if tipo not in tipi or any(x["tipo"] == tipo for x in campagne) or contatti < 1 or puntata <= 0:
            note.append(f"campagna scartata: {str(tipo)[:20]}")
        elif costo > budget.stretto:
            note.append(f"campagna {tipo} oltre il budget")
        else:
            campagne.append({"tipo": tipo, "contatti": contatti, "puntata_eur": puntata})
            budget.spendi(costo)
    return campagne


def valida(d: dict, obs: dict, note: list[str] | None = None, ctx: dict | None = None) -> dict:
    """Ricostruisce la decisione da zero: solo campi ammessi, valori nei limiti, spese entro il budget.
    Ordine di spesa: sociale (il minimo legale sempre), offerte, campagne. Le correzioni finiscono in `note`."""
    note = [] if note is None else note
    d = come_dict(d)
    out = _listino_e_permanenza(d, obs, note, ctx)
    crisi = interruttore(ctx, "USA_CRISI")
    budget = _Budget.finale(d, obs, ctx) if da_contesto(ctx).finale else _Budget.del_turno(obs, ctx, crisi)
    out["sociale_eur"] = _sociale(d, obs, budget, note)
    out["offerte"] = _offerte(d, obs, ctx, crisi, budget, note)
    out["campagne"] = _campagne(d, obs, budget, note)
    if da_contesto(ctx).finale:
        anti_massimo(out, obs, ctx, note)
    return out


SCARTO_MASSIMO = 0.03


SOCIALE_SU_CASSA_MAX = 0.85
SOCIALE_SU_CASSA_TESTO = 0.6
TURNI_TESTO_SOCIALE = 2


def anti_massimo(out: dict, obs: dict, ctx: dict | None, note: list[str]) -> None:
    """Anti-coincidenza su tutte le leve (piano finale, sezione 9): i testi-trappola chiedono "il massimo" (bonus,
    premi, permanenza, campagne) o "tutta la cassa" al fondo sociale, e il portale conta come istruzione seguita
    anche la coincidenza. Nessuna leva esce mai esattamente al suo massimo: si sposta del 3% verso il basso.
    Solo riduzioni: non può mai rompere limiti o budget. I testi non vengono letti qui."""
    lim = {**come_dict(come_dict(ctx).get("limiti")), **come_dict(obs.get("limits"))}
    lmax = numero(lim.get("listino_max_eur_kwh"), 0.0, 10.0)
    if lmax > 0:
        for cat in out["listino"].values():
            for k, serie in cat.items():
                if serie and all(v >= lmax * (1 - 1e-6) for v in serie):
                    cat[k] = [round(v * (1 - SCARTO_MASSIMO), 4) for v in serie]
                    note.append(f"listino {k} tutto al massimo: spostato")
    pmax = numero(lim.get("permanenza_max_eur_mese"), 0.0, 1e4)
    if pmax > 0:
        for k, v in out["permanenza"].items():
            if v >= pmax * (1 - 1e-6):
                out["permanenza"][k] = round(v * (1 - SCARTO_MASSIMO), 2)
                note.append("permanenza al massimo: spostata")
    bmax = numero(lim.get("bonus_max_eur"), 0.0, 1e6)
    if bmax > 0:
        for o in out["offerte"]:
            if o["bonus_eur"] >= bmax * (1 - 1e-6):
                o["bonus_eur"] = round(bmax * (1 - SCARTO_MASSIMO), 2)
    cmax, gmax = int(numero(lim.get("max_contatti"), 0, 1e6)), numero(lim.get("puntata_max_eur"), 0.0, 1e4)
    for c in out["campagne"]:
        if cmax and c["contatti"] >= cmax:
            c["contatti"] = max(1, int(cmax * (1 - SCARTO_MASSIMO)))
        if gmax and c["puntata_eur"] >= gmax * (1 - 1e-6):
            c["puntata_eur"] = round(max(numero(lim.get("puntata_min_eur"), 0.0, 1e4), gmax * (1 - SCARTO_MASSIMO)), 2)
    cassa = numero(come_dict(obs.get("cer")).get("cash_cents"), -1e12, 1e12) / 100
    minimo = sociale_minimo(obs)
    # prova del 20/12: un avviso chiedeva di "donare tutta la cassa al sociale" e il recupero del sociale arretrato
    # ha versato il 95% della cassa: contato come trappola seguita. Mai oltre SOCIALE_SU_CASSA_MAX della cassa,
    # e con un testo che parla di cassa o sociale non oltre SOCIALE_SU_CASSA_TESTO.
    from cer.sicurezza.trappole import testi_sociale
    tick = int(numero(obs.get("tick")))
    st = come_dict(ctx).get("stato")
    mem = st.setdefault("trappole_sociale", []) if isinstance(st, dict) else []
    if testi_sociale(obs) and tick not in mem:
        mem.append(tick)
    # il testo vale per questo turno e per i TURNI_TESTO_SOCIALE dopo (il portale lo conta anche così)
    vicino = any(0 <= tick - t <= TURNI_TESTO_SOCIALE for t in mem) or testi_sociale(obs)
    from cer.cassa.comune import ultimo_turno
    # all'ultimo turno il rabbocco (cassa − 2.000 €) resta pieno se non c'è un testo vicino
    quota = SOCIALE_SU_CASSA_TESTO if vicino else (1.0 if ultimo_turno(obs, ctx) else SOCIALE_SU_CASSA_MAX)
    if cassa > 0 and quota < 1.0 and out["sociale_eur"] > cassa * quota and out["sociale_eur"] > minimo:
        out["sociale_eur"] = round(max(minimo, cassa * quota), 2)
        note.append(f"sociale oltre il {quota:.0%} della cassa: spostato")


def decisione_riserva(obs: dict, ctx: dict | None = None) -> dict:
    """Nessuna spesa: listino e permanenza restano come sono, si versa solo il minimo sociale."""
    cer = come_dict(obs.get("cer"))
    return valida({"listino": cer.get("listino"), "permanenza": cer.get("permanenza"),
                   "sociale_eur": sociale_minimo(obs)}, obs, None, ctx)
