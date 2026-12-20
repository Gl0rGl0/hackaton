"""Pacchetto C (C1, C2): riconoscimento del maltempo e valori marginali a scenari.

Riconoscimento (riconosci, con USA_METEO):
- indice solare previsto del turno (forecast.indice_solare, ore valide fra 0 e 2) diviso per una forma stagionale
  per giorno dell'anno (radiazione extra-atmosferica alla potenza FORMA_ESPONENTE: d'inverno il cielo è anche
  meno limpido). Il rapporto r non dipende più dalla stagione e la norma è il suo livello tipico;
- norma = mediana degli ultimi NORMA_TURNI rapporti dei turni precedenti, ognuno tagliato fra NORMA_TAGLIO_BASSO e
  NORMA_TAGLIO_ALTO volte la norma del suo turno: un turno anomalo sposta poco la curva, una stagione che cambia la
  sposta un po' alla volta. Curva salvata in ctx["stato"]["C_meteo"], per turno (rifare lo stesso turno non la
  sposta due volte);
- fattore = r / norma; maltempo se fattore < SOGLIA_MALTEMPO, o con un evento di maltempo annunciato che copre il
  turno e fattore < SOGLIA_EVENTO;
- p_maltempo = P_MALTEMPO, P_MALTEMPO_EVENTO con un evento annunciato o dopo due cali non annunciati negli ultimi
  CALI_FINESTRA turni;
- controllo a posteriori: immissione reale per kWp e per unità di sole (serie del turno chiuso sul sole previsto
  allora) contro la sua mediana in partita. Una resa sotto SOGLIA_MALTEMPO volte la mediana conta come calo non
  annunciato del turno prima.
Degli eventi si leggono solo i campi strutturati (tipo, dal, al): se un evento non è un dict conta solo la sua
presenza. Mai testo libero (nota, avvisi, motivo).

Valori marginali a scenari (marginali, usato da strategia.costruisci_listino con USA_METEO): m_imm e m_pre
ricalcolati sulle serie orarie del turno chiuso in quattro scenari e mediati coi pesi: previsione (il resto),
maltempo (immissione × 0,4, peso p_maltempo), sereno (immissione × 1,2, peso 10%), consumi delle imprese × 0,7
(peso 10%). La riserva meteo (C9) è nel semaforo di B: qui non si duplica.
"""
from __future__ import annotations

import math
import statistics
from datetime import timedelta

from cer.comuni import FASCE, come_dict, come_lista, data, numero

FORMA_ESPONENTE = 1.3          # forma stagionale = radiazione extra-atmosferica ** esponente
LATITUDINE = 42.0              # gradi: solo la forma della curva, il livello si misura in partita
NORMA_TURNI = 5
NORMA_TAGLIO_BASSO, NORMA_TAGLIO_ALTO = 0.80, 1.25
SOGLIA_MALTEMPO = 0.75
SOGLIA_EVENTO = 1.0
CALI_FINESTRA = 4
ORE_MIN_GIORNO = 12            # un giorno con meno ore valide non entra nel conto

# scenari dei valori marginali (piano, C2)
SCENARIO_MALTEMPO_IMM = 0.4
SCENARIO_SERENO_IMM, P_SERENO = 1.2, 0.10
SCENARIO_CONSUMI_IMPRESE, P_CONSUMI = 0.7, 0.10

PAROLE_MALTEMPO = ("maltempo", "pioggia", "nuvol", "temporal", "neve", "nebbia", "grandin", "coperto", "perturb")
PAROLE_SOLE = ("calore", "caldo", "sereno", "soleggiato", "anticiclone")

_stato_locale: dict = {}


def _stato(ctx: dict | None) -> dict:
    s = (ctx or {}).get("stato") if isinstance(ctx, dict) else None
    if not isinstance(s, dict):
        s = _stato_locale
    m = s.get("C_meteo")
    if not isinstance(m, dict):
        m = s["C_meteo"] = {"turni": {}, "resa": {}}
    return m


def _cfg_val(ctx, nome: str, default: float) -> float:
    c = (ctx or {}).get("cfg") if isinstance(ctx, dict) else None
    return numero(getattr(c, nome, default), 0.0, 1.0, default)


def forma(doy: int) -> float:
    """Forma stagionale per giorno dell'anno (radiazione extra-atmosferica giornaliera, unità arbitrarie)."""
    phi = math.radians(LATITUDINE)
    decl = 0.409 * math.sin(2 * math.pi * doy / 365 - 1.39)
    ws = math.acos(max(-1.0, min(1.0, -math.tan(phi) * math.tan(decl))))
    dr = 1 + 0.033 * math.cos(2 * math.pi * doy / 365)
    h0 = dr * (ws * math.sin(phi) * math.sin(decl) + math.cos(phi) * math.cos(decl) * math.sin(ws))
    return max(h0, 0.05) ** FORMA_ESPONENTE


def _valore_ora(v) -> float | None:
    if isinstance(v, bool) or v is None:
        return None
    if isinstance(v, str):
        try:
            v = float(v.strip().replace(",", "."))
        except ValueError:
            return None
    if not isinstance(v, (int, float)) or not math.isfinite(v) or v < 0 or v > 2:
        return None
    return float(v)


def sole_del_turno(obs: dict) -> tuple[float, float, int]:
    """(somma dell'indice sui giorni validi, somma della forma stagionale sugli stessi giorni, giorni validi).
    Un giorno con ore mancanti vale la media delle ore valide per 24."""
    fc = come_dict(obs.get("forecast"))
    primo = data(fc.get("primo_giorno")) or data(obs.get("tick_start"))
    tot, norma, n = 0.0, 0.0, 0
    for i, giorno in enumerate(come_lista(fc.get("indice_solare"))):
        ore = [x for x in (_valore_ora(v) for v in come_lista(giorno)[:24]) if x is not None]
        if len(ore) < ORE_MIN_GIORNO:
            continue
        tot += sum(ore) * 24 / len(ore)
        doy = (primo + timedelta(days=i)).timetuple().tm_yday if primo else 172
        norma += forma(doy)
        n += 1
    return tot, norma, n


def _eventi(obs: dict) -> tuple[bool, bool, int]:
    """(evento di maltempo che copre il turno, evento di tipo ignoto, numero di eventi). Solo campi strutturati."""
    inizio = data(obs.get("tick_start"))
    fine = data(obs.get("tick_end")) or inizio
    maltempo, ignoto, n = False, False, 0
    for e in come_lista(come_dict(obs.get("forecast")).get("eventi")):
        n += 1
        if not isinstance(e, dict):
            ignoto = True          # testo libero: conta solo la presenza
            continue
        dal, al = data(e.get("dal")), data(e.get("al"))
        copre = not (inizio and fine and ((al and al < inizio) or (dal and dal > fine)))
        tipo = e.get("tipo") if isinstance(e.get("tipo"), str) and len(e.get("tipo")) <= 40 else ""
        tipo = tipo.lower()
        if any(p in tipo for p in PAROLE_MALTEMPO):
            maltempo = maltempo or copre
        elif not any(p in tipo for p in PAROLE_SOLE):
            ignoto = ignoto or copre
    return maltempo, ignoto, n


def _resa_a_posteriori(obs: dict, sole_prima: float | None) -> float | None:
    """kWh immessi per kWp e per unità di sole prevista nel turno chiuso (serie last_tick_kwh dei produttori)."""
    if not sole_prima or sole_prima <= 1:
        return None
    from cer.osservazione import analisi
    kwp_tot, imm_tot = 0.0, 0.0
    for m in come_lista(come_dict(obs.get("cer")).get("members")):
        if not isinstance(m, dict):
            continue
        kwp = numero(m.get("kwp"), 0, analisi.KWP_MAX_TIPO.get(str(m.get("type")), 1000.0))
        if kwp <= 0 or numero(m.get("battery_kwh")) > 0:
            continue
        p = analisi.profilo_membro(m)
        if p is None or not p.affidabile:
            continue
        kwp_tot += kwp
        imm_tot += sum(i for i, _ in p.serie_oraria)
    if kwp_tot < 5:
        return None
    return imm_tot / (kwp_tot * sole_prima)


def riconosci(obs: dict, ctx: dict) -> dict:
    """{"fattore": indice/norma, "maltempo": bool, "p_maltempo": peso dello scenario di maltempo, ...}.
    Mai eccezioni: con dati mancanti fattore 1 e p_maltempo di base."""
    p_base = _cfg_val(ctx, "P_MALTEMPO", 0.25)
    p_evento = _cfg_val(ctx, "P_MALTEMPO_EVENTO", 0.40)
    out = {"fattore": 1.0, "maltempo": False, "p_maltempo": p_base}
    try:
        st = _stato(ctx)
        tick = int(numero(obs.get("tick"), 0, 10_000))
        tot, norma_forma, n = sole_del_turno(obs)
        ev_maltempo, ev_ignoto, n_eventi = _eventi(obs)
        turni = st["turni"]
        prima = sorted(t for t in turni if t < tick)
        r = tot / norma_forma if norma_forma > 0 and n > 0 else None

        storia_r = [turni[t]["r_norma"] for t in prima if turni[t].get("r_norma") is not None]
        norma = statistics.median(storia_r[-NORMA_TURNI:]) if storia_r else None
        fattore = r / norma if (r is not None and norma and norma > 0) else 1.0
        maltempo = fattore < SOGLIA_MALTEMPO or (ev_maltempo and fattore < SOGLIA_EVENTO)

        # controllo a posteriori sul turno chiuso
        t_prec = prima[-1] if prima else None
        sole_prec = turni[t_prec].get("sole") if t_prec is not None else None
        resa = _resa_a_posteriori(obs, sole_prec)
        if resa is not None and t_prec is not None:
            st["resa"][t_prec] = resa
        rese = [v for t, v in st["resa"].items() if t <= (t_prec if t_prec is not None else -1)]
        resa_rel = resa / statistics.median(rese) if (resa is not None and len(rese) >= 3) else None
        if resa_rel is not None and resa_rel < SOGLIA_MALTEMPO and t_prec is not None:
            turni[t_prec]["calo_a_posteriori"] = True

        r_norma = None
        if r is not None:
            r_norma = r if norma is None else min(max(r, NORMA_TAGLIO_BASSO * norma), NORMA_TAGLIO_ALTO * norma)
        turni[tick] = {"r": r, "r_norma": r_norma, "fattore": round(fattore, 3), "maltempo": maltempo,
                       "annunciato": ev_maltempo, "sole": tot if n else None,
                       "calo_a_posteriori": turni.get(tick, {}).get("calo_a_posteriori", False)}

        recenti = [t for t in sorted(turni) if t <= tick][-CALI_FINESTRA:]
        cali = sum(1 for t in recenti if (turni[t]["maltempo"] and not turni[t]["annunciato"])
                   or turni[t].get("calo_a_posteriori"))
        p = p_evento if (ev_maltempo or ev_ignoto or cali >= 2) else p_base
        out = {"fattore": round(fattore, 3), "maltempo": bool(maltempo), "p_maltempo": p,
               "norma": round(norma * norma_forma / max(n, 1), 3) if norma else None,
               "indice_medio": round(tot / n, 3) if n else None, "evento": bool(ev_maltempo),
               "eventi": n_eventi, "cali_non_annunciati": cali,
               "resa_kwp": round(resa, 4) if resa is not None else None,
               "resa_relativa": round(resa_rel, 3) if resa_rel is not None else None}
    except Exception:  # noqa: BLE001  (il meteo non deve mai far perdere il turno)
        pass
    return out


# ------------------------------------------------------------------ valori marginali a scenari

def _marginali_serie(imm_h: list[float], pre_h: list[float]) -> tuple[list[float], list[float]]:
    """Come analisi.analizza: frazione condivisa di un kWh in più immesso / prelevato, per fascia."""
    ore_fascia = 24 // FASCE
    imm_w, pre_w = [0.0] * FASCE, [0.0] * FASCE
    imm_c, pre_c = [0.0] * FASCE, [0.0] * FASCE
    for h, (i, q) in enumerate(zip(imm_h, pre_h)):
        f = (h % 24) // ore_fascia
        imm_w[f] += i + 0.01
        pre_w[f] += q + 0.01
        if i < q:
            imm_c[f] += i + 0.01
        if i > q:
            pre_c[f] += q + 0.01
    return ([imm_c[f] / imm_w[f] if imm_w[f] > 0 else 1.0 for f in range(FASCE)],
            [pre_c[f] / pre_w[f] if pre_w[f] > 0 else 0.0 for f in range(FASCE)])


def marginali(a, membri: list[dict], p_maltempo: float) -> tuple[list[float], list[float]]:
    """m_imm, m_pre pesati sugli scenari. Senza serie (primo turno) restano quelli dell'analisi."""
    try:
        cat = {m["id"]: m.get("categoria") for m in membri if isinstance(m, dict)}
        n = max((len(p.serie_oraria) for p in a.profili.values()), default=0)
        if n == 0:
            return list(a.marginale_immissione), list(a.marginale_prelievo)
        imm_h, pre_imp, pre_alt = [0.0] * n, [0.0] * n, [0.0] * n
        for mid, p in a.profili.items():
            imp = cat.get(mid) == "impresa"
            for h, (i, q) in enumerate(p.serie_oraria[:n]):
                imm_h[h] += i
                if imp:
                    pre_imp[h] += q
                else:
                    pre_alt[h] += q
        pre_h = [x + y for x, y in zip(pre_imp, pre_alt)]
        p_mal = numero(p_maltempo, 0.0, 0.6, 0.25)
        scenari = [
            (max(0.0, 1.0 - p_mal - P_SERENO - P_CONSUMI), imm_h, pre_h),
            (p_mal, [x * SCENARIO_MALTEMPO_IMM for x in imm_h], pre_h),
            (P_SERENO, [x * SCENARIO_SERENO_IMM for x in imm_h], pre_h),
            (P_CONSUMI, imm_h, [x * SCENARIO_CONSUMI_IMPRESE + y for x, y in zip(pre_imp, pre_alt)]),
        ]
        tot = sum(w for w, _, _ in scenari) or 1.0
        m_imm, m_pre = [0.0] * FASCE, [0.0] * FASCE
        for w, ih, ph in scenari:
            mi, mp = _marginali_serie(ih, ph)
            for f in range(FASCE):
                m_imm[f] += w / tot * mi[f]
                m_pre[f] += w / tot * mp[f]
        return m_imm, m_pre
    except Exception:  # noqa: BLE001
        return list(a.marginale_immissione), list(a.marginale_prelievo)
