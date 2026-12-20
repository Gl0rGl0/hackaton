"""Pacchetto C: listino di partenza (C5), limite di variazione per voce (C3), prezzo di tenuta delle imprese (C6),
retention a MARGINE_RETENTION (C7). Chiamato da strategia.decide solo con USA_APERTURA.

- obiettivo (prima dei tetti): fino all'apertura i premi attesi del turno restano entro QUOTA_PARTENZA dell'acconto
  atteso (livello sostenibile tutto l'inverno); dall'apertura il prelievo diurno delle imprese non scende sotto il
  livello che vale MARGINE_RETENTION volte il miglior concorrente (listini altrui: mediana degli ultimi 2 turni)
  per ogni azienda con valore in avanti positivo, entro QUOTA_MAX_AL_MEMBRO del suo valore in avanti; retention
  delle famiglie libere con margine in avanti positivo se il guadagno atteso supera il costo.
- limita_variazione (dopo i tetti): ogni voce fra −CALO_MAX_VOCE e +AUMENTO_MAX_VOCE del listino attuale
  (obs.cer.listino); da zero è ammesso un primo valore; prima dell'apertura solo aumenti; la tenuta fa da pavimento
  e può superare il +30%. Semaforo: giallo/arancione solo la tenuta sale; rosso nessun aumento e un solo taglio
  libero per episodio.
- marginali_listino: media mobile su 2 turni dei valori marginali (USA_APERTURA) e scenari meteo (USA_METEO).
Listino d'attacco (C8): non ancora fatto. Memoria in ctx["stato"] con chiavi "C_*", per turno (idempotente).
Mai eccezioni verso decide: ogni parte è protetta e in caso di errore lascia il listino com'è.
"""
from __future__ import annotations

import dataclasses
import math
import statistics

from cer import config, mercato
from cer.comuni import CATEGORIE, FASCE, come_dict, come_lista, limite, numero

EPS = 1e-4
QUOTA_PARTENZA = 0.50          # premi attesi su acconto atteso fino all'apertura (C5)
P_USCITA = 0.5                 # probabilità di perdere un membro non difeso (retention C7)
GIORNO_RISERVA = (2, 3)
_stato_locale: dict = {}


def _stato(ctx) -> dict:
    s = come_dict(ctx).get("stato")
    return s if isinstance(s, dict) else _stato_locale


def _tick(obs) -> int:
    return int(numero(come_dict(obs).get("tick"), 0, 100_000))


def _listino_attuale(obs: dict, hi: float) -> dict:
    prima = come_dict(come_dict(obs.get("cer")).get("listino"))
    return {c: {k: [numero(v, 0, hi) for v in (come_lista(come_dict(prima.get(c)).get(k)) + [0.0] * FASCE)[:FASCE]]
                for k in ("immissione", "prelievo")} for c in CATEGORIE}


def aperto(obs: dict, ctx: dict) -> bool:
    """Mercato aperto: dal contesto (E) o, se manca, da un candidato con cer_attuale. Una volta aperto resta aperto."""
    st = _stato(ctx)
    tick = _tick(obs)
    flag = come_dict(come_dict(ctx).get("apertura")).get("aperto") is True
    if not flag:
        flag = any(isinstance(come_dict(c).get("cer_attuale"), str) and come_dict(c).get("cer_attuale")
                   for c in come_lista(come_dict(obs.get("market")).get("candidates")))
    dal = st.get("C_aperto_dal")
    if flag and (dal is None or tick < dal):
        st["C_aperto_dal"] = dal = tick
    return dal is not None and tick >= dal


def _semaforo(ctx) -> str:
    liv = come_dict(come_dict(ctx).get("semaforo")).get("livello")
    return liv if liv in ("verde", "giallo", "arancione", "rosso") else "verde"


def _margine(ctx, cfg) -> float:
    piano_b = come_lista(come_dict(come_dict(ctx).get("segnali")).get("piano_b"))
    return cfg.MARGINE_RETENTION_ALLARME if "difesa_rafforzata" in piano_b else cfg.MARGINE_RETENTION


def _fasce_diurne(a) -> tuple[int, ...]:
    per_kwp = list(getattr(a, "kwh_per_kwp_giorno", []) or [])
    if len(per_kwp) == FASCE and max(per_kwp) > 0:
        d = tuple(f for f in range(FASCE) if per_kwp[f] >= 0.25 * max(per_kwp))
        if d:
            return d
    return GIORNO_RISERVA


def _valore(lst: dict, cat: str, imm, pre) -> float:
    return sum(lst[cat]["immissione"][f] * imm[f] + lst[cat]["prelievo"][f] * pre[f] for f in range(FASCE))


# ------------------------------------------------------------------ concorrenti (mediana di 2 turni)

def _concorrenti(obs: dict, ctx: dict) -> list[tuple[list[dict], list[dict]]]:
    st = _stato(ctx)
    tick = _tick(obs)
    storia = st.setdefault("C_conc", {})
    oggi = {i: (l, p) for i, l, p in mercato.listini_concorrenti(obs, come_dict(obs.get("cer")).get("id"))}
    storia[tick] = oggi
    for t in [t for t in storia if t < tick - 3]:
        del storia[t]
    ieri = storia.get(tick - 1, {})
    out = []
    for i, (l, p) in oggi.items():
        lst, perm = [l], [p]
        if i in ieri:
            lst.append(ieri[i][0])
            perm.append(ieri[i][1])
        out.append((lst, perm))
    return out


def _valore_conc(conc, cat: str, imm, pre, mesi: float) -> float:
    best = 0.0
    for lst, perm in conc:
        v = statistics.median(_valore(l, cat, imm, pre) + p[cat] * mesi for l, p in zip(lst, perm))
        best = max(best, v)
    return best


# ------------------------------------------------------------------ valore in avanti

# riserva prudente se valore.in_avanti manca o torna zero: incentivo lordo annuo per tipo (circa 70% delle stime
# della sezione 2a) e peso dei mesi che restano
_ANNUO_RISERVA = {"piccola_industria": 3600.0, "produttore_immissione_totale": 1500.0, "pmi_consumatrice": 900.0,
                  "pmi_prosumer": 500.0, "famiglia_prosumer": 80.0, "famiglia_consumatrice": 60.0}
_MESI = [1, 3, 5, 7, 12, 13, 13, 13, 11, 10, 7, 5]


def _avanti(m: dict, a, obs: dict, ctx: dict) -> float:
    consumo = sum(m.get("prelievo") or []) * 365 / max(a.giorni, 1.0)
    prof = {"tipo": m.get("tipo"), "kwp": numero(m.get("kwp")), "consumo_kwh": consumo, "misurato": True,
            "dal": str(obs.get("tick_start") or "")[:10] or None, "tariffa": a.tariffa}
    try:
        from cer.offerte import valore
        v = numero(come_dict(valore.in_avanti(prof, ctx)).get("incentivo_eur"))
        if v > 0:
            return v
    except Exception:  # noqa: BLE001
        pass
    mese = int(numero(str(obs.get("tick_start") or "")[5:7], 1, 12, 1))
    resto = sum(_MESI[mese - 1:]) / sum(_MESI)
    return _ANNUO_RISERVA.get(str(m.get("tipo")), 60.0) * resto * 0.8


def _bisezione(ok, lo: float, hi: float) -> float | None:
    """Il più piccolo x in [lo, hi] con ok(x) vero (ok monotona crescente), None se ok(hi) è falso."""
    if ok(lo):
        return lo
    if not ok(hi):
        return None
    for _ in range(40):
        mid = (lo + hi) / 2
        if ok(mid):
            hi = mid
        else:
            lo = mid
    return hi


def _con_livello(lst: dict, cat: str, fasce, livello: float, canale: str = "prelievo") -> dict:
    out = {c: {k: list(v) for k, v in lst[c].items()} for c in lst}
    for f in fasce:
        out[cat][canale][f] = max(out[cat][canale][f], livello)
    return out


# ------------------------------------------------------------------ C5, C6, C7

def _partenza(listino, a, obs, membri, ic, cfg) -> None:
    """C5: fino all'apertura premi attesi del turno entro QUOTA_PARTENZA dell'acconto atteso."""
    if membri:
        premi = sum(_valore(listino, m["categoria"], m["immissione"], m["prelievo"]) for m in membri)
        entrata = a.tariffa * sum(a.condivisa_per_fascia) * (a.giorni * 24 / max(a.ore_osservate, 1))
    else:  # primo turno, nessuna serie: immissione stimata dagli impianti e dal sole previsto, tutta condivisa
        sole = mercato.solare_fasce(obs)
        premi, imm_tot = 0.0, 0.0
        for m in come_lista(come_dict(obs.get("cer")).get("members")):
            m = come_dict(m)
            kwp = numero(m.get("kwp"), 0, 5000)
            if kwp <= 0:
                continue
            cat = "impresa" if m.get("category") == "impresa" else "non_impresa"
            fr = mercato.FRAZIONE_IMMESSA.get(str(m.get("type")), 0.6)
            imm = [kwp * fr * mercato.PR_FOTOVOLTAICO * sole[f] for f in range(FASCE)]
            premi += sum(listino[cat]["immissione"][f] * imm[f] for f in range(FASCE))
            imm_tot += sum(imm[f] * min(1.0, a.marginale_immissione[f]) for f in range(FASCE))
        entrata = a.tariffa * imm_tot
    tetto = QUOTA_PARTENZA * cfg.QUOTA_ACCONTO * entrata
    ic["partenza"] = {"premi": round(premi, 2), "tetto": round(tetto, 2)}
    if premi > tetto and premi > 0:
        f = max(tetto, 0.0) / premi
        for c in CATEGORIE:
            for k in ("immissione", "prelievo"):
                listino[c][k] = [round(v * f, 4) for v in listino[c][k]]
        ic["partenza"]["fattore"] = round(f, 3)


def _tenuta(listino, a, obs, membri, ctx, cfg, conc, M, perm, info, ic) -> None:
    """C6: per ogni azienda con valore in avanti positivo il nostro valore (listino più permanenza) arriva a M volte
    il miglior concorrente, entro QUOTA_MAX_AL_MEMBRO del valore in avanti. Prima leva: prelievo diurno delle
    imprese; seconda leva, per le aziende che immettono (industrie e PMI prosumer): immissione delle imprese.
    Oltre il tetto l'azienda si lascia andare (regola 6 della sezione 4)."""
    hi = numero(limite(obs, "listino_max_eur_kwh", 0.3))
    D = _fasce_diurne(a)
    mesi = a.giorni / 30.4
    R = max(1, a.turni_rimasti)
    Q = cfg.QUOTA_MAX_AL_MEMBRO
    imprese = []
    for m in membri:
        if m["categoria"] != "impresa":
            continue
        inc = _avanti(m, a, obs, ctx)
        if inc > 0:
            imprese.append((m, inc, M * _valore_conc(conc, "impresa", m["immissione"], m["prelievo"], mesi)))
    voci = info.setdefault("C_tenuta_voci", {})
    esito = {"fasce": list(D), "margine": M}
    for canale, fasce in (("prelievo", D), ("immissione", tuple(range(FASCE)))):
        livello, tenute, lasciate, gia_ok = 0.0, 0, 0, 0
        for m, inc, target in imprese:
            v = lambda L: (_valore(_con_livello(listino, "impresa", fasce, L, canale), "impresa", m["immissione"],  # noqa: E731
                                   m["prelievo"]) + perm * mesi)
            if v(0.0) >= target:
                gia_ok += 1
                continue
            serve = _bisezione(lambda L: v(L) >= target, 0.0, hi)
            if serve is None or v(serve) * R > Q * inc:
                lasciate += 1
                continue
            tenute += 1
            livello = max(livello, serve)
        livello = min(hi, math.ceil(livello * 1e4) / 1e4)
        if livello > 0:
            for f in fasce:
                listino["impresa"][canale][f] = max(listino["impresa"][canale][f], livello)
                voci[f"impresa.{canale}.{f}"] = livello
        esito[canale] = {"livello": livello, "tenute": tenute, "gia_ok": gia_ok, "lasciate": lasciate}
    ic["tenuta"] = esito


def _retention(listino, a, obs, membri, ctx, cfg, conc, M, perm, ic) -> None:
    """C7 per le famiglie libere con margine in avanti positivo: scala il listino non_impresa se conviene."""
    hi = numero(limite(obs, "listino_max_eur_kwh", 0.3))
    mesi = a.giorni / 30.4
    R = max(1, a.turni_rimasti)
    Q = cfg.QUOTA_MAX_AL_MEMBRO
    cand = []
    for m in membri:
        if m["categoria"] != "non_impresa" or m["bloccato"]:
            continue
        v_l = _valore(listino, "non_impresa", m["immissione"], m["prelievo"])
        if v_l < 1e-6:
            continue
        inc = _avanti(m, a, obs, ctx)
        margine = inc - (v_l + perm * mesi + mercato.GESTIONE_PER_MEMBRO) * R
        if margine <= 0:
            continue
        target = M * _valore_conc(conc, "non_impresa", m["immissione"], m["prelievo"], mesi)
        if v_l + perm * mesi >= target:
            continue
        s = (target - perm * mesi) / v_l
        if (s * v_l + perm * mesi) * R > Q * inc:
            continue
        cand.append((s, margine))
    if not cand:
        return
    costo = sum(_valore(listino, "non_impresa", m["immissione"], m["prelievo"]) for m in membri if m["categoria"] == "non_impresa")
    best_s, best_g = 1.0, 0.0
    for s, _ in sorted(cand):
        g = sum(P_USCITA * mg for s2, mg in cand if s2 <= s) - (s - 1) * costo * R
        if g > best_g:
            best_s, best_g = s, g
    if best_s > 1.0:
        for k in ("immissione", "prelievo"):
            listino["non_impresa"][k] = [round(min(hi, v * best_s), 4) for v in listino["non_impresa"][k]]
    ic["retention"] = {"fattore": round(best_s, 3), "candidati": len(cand)}


def obiettivo(listino: dict, a, obs: dict, membri: list, par: dict, ctx: dict, info: dict) -> None:
    """Prima dei tetti: partenza sostenibile (C5) fino all'apertura, poi tenuta imprese (C6) e retention (C7)."""
    ic = info.setdefault("C", {})
    try:
        cfg = config.da_contesto(ctx)
        ap = aperto(obs, ctx)
        liv = _semaforo(ctx)
        ic.update({"aperto": ap, "semaforo": liv})
        if not ap:  # C5: partenza sostenibile; la tenuta sotto resta, così all'apertura il listino è già pronto
            _partenza(listino, a, obs, membri, ic, cfg)
        if liv == "rosso":
            return
        conc = _concorrenti(obs, ctx)
        M = _margine(ctx, cfg)
        perm = numero(come_dict(par).get("permanenza_eur_mese"), 0, 50)
        _tenuta(listino, a, obs, membri, ctx, cfg, conc, M, perm, info, ic)
        if liv == "verde" and ap:
            _retention(listino, a, obs, membri, ctx, cfg, conc, M, perm, ic)
    except Exception as e:  # noqa: BLE001  (il listino non deve mai far perdere il turno)
        ic["errore"] = repr(e)[:200]


def limita_variazione(listino: dict, obs: dict, ctx: dict, info: dict) -> None:
    """Dopo i tetti: ogni voce fra −CALO_MAX_VOCE e +AUMENTO_MAX_VOCE del listino attuale (C3)."""
    ic = info.setdefault("C", {})
    try:
        cfg = config.da_contesto(ctx)
        st = _stato(ctx)
        tick = _tick(obs)
        hi = numero(limite(obs, "listino_max_eur_kwh", 0.3))
        old = _listino_attuale(obs, hi)
        ap = aperto(obs, ctx)
        liv = _semaforo(ctx)
        livelli = st.setdefault("C_livelli", {})
        livelli[tick] = liv
        rosso_libero = liv == "rosso" and livelli.get(tick - 1) != "rosso"
        tenuta = come_dict(info.get("C_tenuta_voci"))
        corrette = 0
        for c in CATEGORIE:
            for k in ("immissione", "prelievo"):
                nuovi = []
                for f in range(FASCE):
                    n = numero(listino[c][k][f], 0, hi)
                    o = old[c][k][f]
                    t = numero(tenuta.get(f"{c}.{k}.{f}"), 0, hi)
                    up = n if o <= EPS else o * (1 + cfg.AUMENTO_MAX_VOCE)
                    up = max(up, t)
                    if liv in ("giallo", "arancione"):
                        up = max(o, t)
                    elif liv == "rosso":
                        up = o
                    down = math.ceil(o * (1 - cfg.CALO_MAX_VOCE) * 1e4 - 1e-6) / 1e4 if ap else o
                    if rosso_libero:
                        down = 0.0
                    if t > 0 and liv != "rosso":
                        down = max(down, min(t, up))
                    v = min(max(n, min(down, up)), up)
                    v = round(min(max(v, 0.0), hi), 4)
                    corrette += abs(v - n) > 1e-9
                    nuovi.append(v)
                listino[c][k] = nuovi
        ic["limite_voci"] = {"corrette": corrette, "solo_aumenti": not ap, "rosso_libero": rosso_libero}
    except Exception as e:  # noqa: BLE001
        ic["errore_limite"] = repr(e)[:200]


def marginali_listino(a, membri: list, ctx: dict):
    """Valori marginali per il listino: scenari meteo (USA_METEO) e media mobile su 2 turni (USA_APERTURA).
    Ritorna una copia di `a` con m_imm/m_pre cambiati (l'originale resta intatto per offerte e tetti)."""
    try:
        cfg = config.da_contesto(ctx)
        m_imm, m_pre = list(a.marginale_immissione), list(a.marginale_prelievo)
        if cfg.USA_METEO:
            from cer.osservazione import meteo
            p = numero(come_dict(come_dict(ctx).get("meteo")).get("p_maltempo"), 0, 0.6, cfg.P_MALTEMPO)
            m_imm, m_pre = meteo.marginali(a, membri, p)
        if cfg.USA_APERTURA:
            st = _stato(ctx).setdefault("C_marg", {})
            st[a.tick] = (m_imm, m_pre) if a.ore_osservate > 0 else None
            prima = st.get(a.tick - 1)
            if prima and a.ore_osservate > 0:
                m_imm = [(x + y) / 2 for x, y in zip(m_imm, prima[0])]
                m_pre = [(x + y) / 2 for x, y in zip(m_pre, prima[1])]
        return dataclasses.replace(a, marginale_immissione=m_imm, marginale_prelievo=m_pre)
    except Exception:  # noqa: BLE001
        return a
