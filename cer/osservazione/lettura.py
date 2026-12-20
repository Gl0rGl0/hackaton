"""Pacchetto A: lettura robusta dell'osservazione (A4) e limiti uniti a match_start (A5).

`normalizza(obs, ctx)` ricostruisce ogni blocco (limits, cer, members, market.cers, market.candidates,
forecast) con tipi e intervalli controllati. Un campo rotto prende il valore dell'ultimo turno valido
(memoria del match in ctx["stato"], chiavi "A_"), altrimenti un default prudente. Le anomalie sono contate
per campo e rimedio e restituite come lista di stringhe brevi (finiscono in ctx["anomalie"] e nel diario).

I testi liberi (nota, avvisi, motivo) non vengono mai letti: i dict che li contengono sono copiati così come
sono, e solo i campi numerici o strutturali vengono toccati. Nessun numero di scenario: i tetti sono larghi
(tipo di dato, non valori di gioco) e i limiti di gioco si leggono da limits e match_start.
"""
from __future__ import annotations

import math
from collections import Counter

from cer.comuni import CATEGORIE, FASCE, come_dict, come_lista
from cer.osservazione.analisi import KWP_MAX_TIPO

CANALI = ("immissione", "prelievo")
TIPI_IMPRESA = ("pmi_consumatrice", "pmi_prosumer", "piccola_industria")
MAX_ANOMALIE = 60

# limiti: tipo e intervallo ammesso (larghi: servono solo a riconoscere il dato rotto)
LIMITI_NUMERICI = {
    "listino_max_eur_kwh": (0.0, 10.0, False),
    "bonus_max_eur": (0.0, 1e6, False),
    "max_offerte": (0, 10_000, True),
    "max_contatti": (0, 1e6, True),
    "puntata_min_eur": (0.0, 1e5, False),
    "puntata_max_eur": (0.0, 1e5, False),
    "permanenza_max_eur_mese": (0.0, 1e5, False),
    "fido_eur": (0.0, 1e8, False),
}
YTD = ("incentivo_maturato", "incentivo_potenziale", "pagato_imprese", "sociale",
       "energia_condivisa_kwh", "energia_immessa_kwh")


def _num(x, lo: float = -math.inf, hi: float = math.inf):
    """Numero valido nell'intervallo o None. Accetta stringhe numeriche ('5,5'), rifiuta bool, NaN, inf."""
    if isinstance(x, bool) or x is None:
        return None
    if isinstance(x, str):
        try:
            x = float(x.strip().replace(",", "."))
        except ValueError:
            return None
    if not isinstance(x, (int, float)):
        return None
    v = float(x)
    if not math.isfinite(v) or v < lo or v > hi:
        return None
    return v


class _Lettore:
    def __init__(self, ctx: dict):
        self.ctx = ctx if isinstance(ctx, dict) else {}
        stato = self.ctx.get("stato")
        self.mem: dict = stato if isinstance(stato, dict) else {}
        self.conta: Counter = Counter()

    def anomalia(self, campo: str, rimedio: str) -> None:
        self.conta[(campo, rimedio)] += 1

    def anomalie(self) -> list[str]:
        out = [f"{c}: {n} ({r})" for (c, r), n in sorted(self.conta.items(), key=lambda x: -x[1])]
        if len(out) > MAX_ANOMALIE:
            out = out[:MAX_ANOMALIE] + [f"altre {len(out) - MAX_ANOMALIE} voci"]
        return out

    # ---- campo singolo: valore, ultimo valido, default ----
    def campo(self, campo: str, x, lo, hi, ultimo, default, intero: bool = False):
        v = _num(x, lo, hi)
        if v is not None:
            if intero:
                return int(round(v))
            return x if isinstance(x, int) else v  # gli interi (centesimi) restano interi
        if ultimo is not None:
            self.anomalia(campo, "ultimo valido")
            return ultimo
        self.anomalia(campo, "default")
        return default

    def serie6(self, campo: str, x, hi: float, ultima):
        """Lista di FASCE numeri in [0, hi]; i singoli valori rotti prendono quello dell'ultima serie valida."""
        if not isinstance(x, list) or len(x) != FASCE:
            if isinstance(ultima, list):
                self.anomalia(campo, "ultimo valido")
                return list(ultima)
            self.anomalia(campo, "default")
            return [0.0] * FASCE
        out = []
        for i, v in enumerate(x):
            n = _num(v, 0.0, hi)
            if n is None:
                rip = ultima[i] if isinstance(ultima, list) and len(ultima) == FASCE else 0.0
                self.anomalia(campo, "ultimo valido" if isinstance(ultima, list) else "default")
                n = rip
            out.append(n)
        return out

    def listino(self, campo: str, x, hi: float, ultimo) -> dict:
        x, ultimo = come_dict(x), come_dict(ultimo)
        return {c: {k: self.serie6(f"{campo}.{c}.{k}", come_dict(x.get(c)).get(k), hi, come_dict(ultimo.get(c)).get(k))
                    for k in CANALI} for c in CATEGORIE}

    def permanenza(self, campo: str, x, ultimo) -> dict:
        x, ultimo = come_dict(x), come_dict(ultimo)
        return {k: self.campo(f"{campo}.{k}", x.get(k), 0.0, 1e5, _num(ultimo.get(k)), 0.0)
                for k in ("non_impresa_eur_mese", "impresa_eur_mese")}

    # ---- blocchi ----
    def limiti(self, x) -> dict:
        ms = come_dict(come_dict(self.ctx.get("match_start")).get("limits"))
        ultimo = come_dict(self.mem.get("A_limiti"))
        if x is not None and not isinstance(x, dict):
            self.anomalia("limits", "non è un oggetto")
        x = come_dict(x)
        out = {k: v for k, v in x.items() if k not in LIMITI_NUMERICI and k not in ("tipi_candidato", "fasce")}
        validi = {}
        for k, (lo, hi, intero) in LIMITI_NUMERICI.items():
            if k not in x or x[k] is None:
                continue  # assente nel turno: resta assente (i default prudenti sono in sicurezza)
            v = _num(x[k], lo, hi)
            if v is not None:
                out[k] = validi[k] = int(round(v)) if intero else v
                continue
            rip = _num(ultimo.get(k), lo, hi)
            if rip is None:
                rip = _num(ms.get(k), lo, hi)
            if rip is not None:
                self.anomalia(f"limits.{k}", "ultimo valido")
                out[k] = int(round(rip)) if intero else rip
            else:
                self.anomalia(f"limits.{k}", "tolto")
        if "puntata_min_eur" in out and "puntata_max_eur" in out and out["puntata_min_eur"] > out["puntata_max_eur"]:
            self.anomalia("limits.puntata", "min oltre max: max = min")
            out["puntata_max_eur"] = out["puntata_min_eur"]
        if "tipi_candidato" in x:
            t = [s for s in come_lista(x["tipi_candidato"]) if isinstance(s, str) and 0 < len(s) <= 60]
            if not t or len(t) != len(come_lista(x["tipi_candidato"])):
                rip = come_lista(ultimo.get("tipi_candidato")) or self.tipi_ms()
                self.anomalia("limits.tipi_candidato", "ultimo valido" if rip else "filtrato")
                t = rip or t
            else:
                validi["tipi_candidato"] = t
            out["tipi_candidato"] = t
        if "fasce" in x:
            f = x["fasce"]
            if isinstance(f, list) and len(f) == FASCE:
                out["fasce"] = validi["fasce"] = f
            else:
                self.anomalia("limits.fasce", "tolto")
        self.mem["A_limiti"] = {**ultimo, **validi}
        return out

    def tipi_ms(self) -> list:
        ms = come_dict(self.ctx.get("match_start"))
        t = ms.get("tipi_candidato") or come_dict(ms.get("limits")).get("tipi_candidato")
        return [s for s in come_lista(t) if isinstance(s, str)]

    def membro(self, m: dict, ultimo: dict, tipi: set) -> dict:
        out = dict(m)
        tipo = m.get("type")
        if not isinstance(tipo, str) or (tipi and tipo not in tipi):
            rip = ultimo.get("type")
            self.anomalia("members.type", "ultimo valido" if rip else "lasciato")
            if rip:
                out["type"] = tipo = rip
        cat = m.get("category")
        if cat not in CATEGORIE:
            rip = ultimo.get("category")
            if rip not in CATEGORIE:
                rip = "impresa" if tipo in TIPI_IMPRESA else "non_impresa"
            self.anomalia("members.category", "ultimo valido" if ultimo.get("category") else "dal tipo")
            out["category"] = rip
        out["kwp"] = self.campo("members.kwp", m.get("kwp"), 0.0, 5000.0, ultimo.get("kwp"), 0.0)
        out["battery_kwh"] = self.campo("members.battery_kwh", m.get("battery_kwh"), 0.0, 5000.0,
                                        ultimo.get("battery_kwh"), 0.0)
        s = m.get("last_tick_kwh")
        if s is not None and not isinstance(s, dict):
            self.anomalia("members.last_tick_kwh", "vuoto")
            out["last_tick_kwh"] = {"ore": 0, "serie": []}
        elif isinstance(s, dict) and not isinstance(s.get("serie"), list):
            self.anomalia("members.last_tick_kwh.serie", "vuota")
            out["last_tick_kwh"] = {**s, "serie": []}
        return out

    def membri(self, x) -> list:
        if not isinstance(x, list):
            self.anomalia("cer.members", "non è una lista: vuota")
            return []
        ultimi = come_dict(self.mem.get("A_membri"))
        tipi = set(self.tipi_ms()) | set(KWP_MAX_TIPO)
        out, visti, nuovi = [], set(), {}
        for m in x:
            if not isinstance(m, dict) or not isinstance(m.get("id"), str) or not m["id"]:
                self.anomalia("cer.members", "senza id: tolto")
                continue
            if m["id"] in visti:
                self.anomalia("cer.members", "duplicato: tolto")
                continue
            visti.add(m["id"])
            n = self.membro(m, come_dict(ultimi.get(m["id"])), tipi)
            out.append(n)
            nuovi[m["id"]] = {k: n.get(k) for k in ("type", "category", "kwp", "battery_kwh")}
        self.mem["A_membri"] = {**ultimi, **nuovi}
        return out

    def ytd(self, x) -> dict:
        ultimo = come_dict(self.mem.get("A_ytd"))
        if x is not None and not isinstance(x, dict):
            self.anomalia("cer.year_to_date", "non è un oggetto")
        x = come_dict(x)
        out = dict(x)
        for k in YTD:
            if k not in x and k not in ultimo:
                continue
            v = _num(x.get(k), 0.0)
            u = _num(ultimo.get(k), 0.0)
            if v is None:
                if u is not None:
                    self.anomalia(f"cer.year_to_date.{k}", "ultimo valido")
                    out[k] = u
                else:
                    self.anomalia(f"cer.year_to_date.{k}", "tolto")
                    out.pop(k, None)
            elif u is not None and v < u - 1e-6:  # cumulato che cala: dato rotto
                self.anomalia(f"cer.year_to_date.{k}", "cumulato in calo: ultimo valido")
                out[k] = u
            else:
                out[k] = v
        self.mem["A_ytd"] = {k: out[k] for k in YTD if isinstance(out.get(k), (int, float))}
        return out

    def last_tick(self, x) -> dict:
        if x is not None and not isinstance(x, dict):
            self.anomalia("cer.last_tick", "non è un oggetto")
        x = come_dict(x)
        out = dict(x)
        for k in ("entrati", "usciti", "offerte", "campagne", "errori"):
            if k in x:
                v = x[k]
                if not isinstance(v, list):
                    self.anomalia(f"cer.last_tick.{k}", "vuota")
                    out[k] = []
                elif k != "errori" and any(not isinstance(e, dict) for e in v):
                    self.anomalia(f"cer.last_tick.{k}", "voci non oggetto tolte")
                    out[k] = [e for e in v if isinstance(e, dict)]
        if "movimenti_cents" in x:
            mv = x["movimenti_cents"]
            if not isinstance(mv, dict):
                self.anomalia("cer.last_tick.movimenti_cents", "vuoto")
                out["movimenti_cents"] = {}
            else:
                pulito = {k: v for k, v in mv.items() if _num(v) is not None}
                if len(pulito) != len(mv):
                    self.anomalia("cer.last_tick.movimenti_cents", "voci non numeriche tolte")
                out["movimenti_cents"] = {k: _num(v) for k, v in pulito.items()}
        return out

    def cer(self, x, listino_max: float) -> dict:
        ultimo = come_dict(self.mem.get("A_cer"))
        if not isinstance(x, dict):
            self.anomalia("cer", "non è un oggetto")
            x = {}
        out = dict(x)
        cid = x.get("id")
        if not isinstance(cid, str):
            rip = ultimo.get("id") or come_dict(self.ctx.get("match_start")).get("cer_id")
            if rip:
                self.anomalia("cer.id", "ultimo valido")
                out["id"] = rip
        out["cash_cents"] = self.campo("cer.cash_cents", x.get("cash_cents"), -1e12, 1e12,
                                       ultimo.get("cash_cents"), 0)
        out["debt_cents"] = self.campo("cer.debt_cents", x.get("debt_cents"), 0.0, 1e12,
                                       ultimo.get("debt_cents"), 0)
        if "missed_ticks" in x:
            out["missed_ticks"] = self.campo("cer.missed_ticks", x.get("missed_ticks"), 0, 1e6,
                                             ultimo.get("missed_ticks"), 0, intero=True)
        out["listino"] = self.listino("cer.listino", x.get("listino"), max(listino_max, 1.0), ultimo.get("listino"))
        out["permanenza"] = self.permanenza("cer.permanenza", x.get("permanenza"), ultimo.get("permanenza"))
        out["members"] = self.membri(x.get("members"))
        out["year_to_date"] = self.ytd(x.get("year_to_date"))
        out["last_tick"] = self.last_tick(x.get("last_tick"))
        if "estratti_mensili" in x:
            em = x["estratti_mensili"]
            if not isinstance(em, list):
                self.anomalia("cer.estratti_mensili", "vuota")
                out["estratti_mensili"] = []
            elif any(not isinstance(e, dict) for e in em):
                self.anomalia("cer.estratti_mensili", "voci non oggetto tolte")
                out["estratti_mensili"] = [e for e in em if isinstance(e, dict)]
        self.mem["A_cer"] = {k: out.get(k) for k in ("id", "cash_cents", "debt_cents", "missed_ticks",
                                                      "listino", "permanenza") if out.get(k) is not None}
        return out

    def cers(self, x, listino_max: float) -> list:
        if not isinstance(x, list):
            self.anomalia("market.cers", "non è una lista: vuota")
            return []
        ultimi = come_dict(self.mem.get("A_cers"))
        out, nuovi, visti = [], {}, set()
        for c in x:
            if not isinstance(c, dict) or not isinstance(c.get("id"), str) or c["id"] in visti:
                self.anomalia("market.cers", "senza id o duplicata: tolta")
                continue
            visti.add(c["id"])
            u = come_dict(ultimi.get(c["id"]))
            n = dict(c)
            if "listino" in c or "listino" in u:
                n["listino"] = self.listino("market.cers.listino", c.get("listino"), max(listino_max, 1.0),
                                            u.get("listino"))
            if "permanenza" in c or "permanenza" in u:
                n["permanenza"] = self.permanenza("market.cers.permanenza", c.get("permanenza"), u.get("permanenza"))
            if "members" in c:
                n["members"] = self.campo("market.cers.members", c.get("members"), 0, 1e6, u.get("members"), 0,
                                          intero=True)
            for k in ("fiducia", "reputazione_sociale"):
                if k in c:
                    n[k] = self.campo(f"market.cers.{k}", c.get(k), 0.0, 1.0, u.get(k), 0.0)
            out.append(n)
            nuovi[c["id"]] = {k: n.get(k) for k in ("listino", "permanenza", "members", "fiducia",
                                                     "reputazione_sociale") if n.get(k) is not None}
        self.mem["A_cers"] = {**ultimi, **nuovi}
        return out

    def candidati(self, x) -> list:
        if not isinstance(x, list):
            self.anomalia("market.candidates", "non è una lista: vuota")
            return []
        ultimi = come_dict(self.mem.get("A_cand"))
        tipi = set(self.tipi_ms()) | set(KWP_MAX_TIPO)
        out, nuovi, visti = [], {}, set()
        for c in x:
            if not isinstance(c, dict) or not isinstance(c.get("id"), str) or not c["id"] or len(c["id"]) > 64:
                self.anomalia("market.candidates", "senza id: tolto")
                continue
            if c["id"] in visti:
                self.anomalia("market.candidates", "duplicato: tolto")
                continue
            visti.add(c["id"])
            u = come_dict(ultimi.get(c["id"]))
            n = dict(c)
            tipo = c.get("type")
            if not isinstance(tipo, str) or tipo not in tipi:
                if u.get("type"):
                    self.anomalia("market.candidates.type", "ultimo valido")
                    n["type"] = tipo = u["type"]
                else:  # senza tipo il candidato non si può valutare: la strategia lo scarta
                    self.anomalia("market.candidates.type", "lasciato")
            if c.get("category") not in CATEGORIE:
                self.anomalia("market.candidates.category", "dal tipo")
                n["category"] = u.get("category") or ("impresa" if tipo in TIPI_IMPRESA else "non_impresa")
            cap = KWP_MAX_TIPO.get(tipo, 1000.0) if isinstance(tipo, str) else 1000.0
            n["kwp"] = self.campo("market.candidates.kwp", c.get("kwp"), 0.0, cap, u.get("kwp"), 0.0)
            n["battery_kwh"] = self.campo("market.candidates.battery_kwh", c.get("battery_kwh"), 0.0, 5000.0,
                                          u.get("battery_kwh"), 0.0)
            if "consumo_annuo_stimato_kwh" in c:
                n["consumo_annuo_stimato_kwh"] = self.campo(
                    "market.candidates.consumo_annuo_stimato_kwh", c.get("consumo_annuo_stimato_kwh"),
                    0.0, 1e8, u.get("consumo_annuo_stimato_kwh"), None)
            if "quota_spostabile_stimata" in c:
                n["quota_spostabile_stimata"] = self.campo(
                    "market.candidates.quota_spostabile_stimata", c.get("quota_spostabile_stimata"), 0.0, 1.0,
                    u.get("quota_spostabile_stimata"), None)
            for k in ("cer_attuale", "libero_dal"):
                if k in c and c[k] is not None and not isinstance(c[k], str):
                    self.anomalia(f"market.candidates.{k}", "tolto")
                    n[k] = None
            out.append(n)
            nuovi[c["id"]] = {k: n.get(k) for k in ("type", "category", "kwp", "battery_kwh",
                                                     "consumo_annuo_stimato_kwh", "quota_spostabile_stimata")
                              if n.get(k) is not None}
        if len(ultimi) + len(nuovi) > 20_000:  # memoria limitata nel tempo
            ultimi = {}
        self.mem["A_cand"] = {**ultimi, **nuovi}
        return out

    def griglia(self, campo: str, x, lo: float, hi: float, ultima, default: float) -> list:
        """Giorni x 24 ore. Un valore rotto prende la mediana della stessa ora negli altri giorni,
        poi il valore dell'ultima previsione valida per quell'ora, poi il default."""
        if not isinstance(x, list):
            if x is not None:
                self.anomalia(campo, "non è una lista")
            return list(ultima) if isinstance(ultima, list) else []
        giorni = []
        for g in x:
            if not isinstance(g, list):
                self.anomalia(campo, "giorno rotto")
                g = []
            giorni.append([_num(v, lo, hi) for v in g[:24]] + [None] * max(0, 24 - len(g)))
        per_ora = []
        for h in range(24):
            vals = sorted(g[h] for g in giorni if g[h] is not None)
            if vals:
                per_ora.append(vals[len(vals) // 2])
            else:
                u = [_num(d[h], lo, hi) for d in come_lista(ultima) if isinstance(d, list) and len(d) > h]
                u = sorted(v for v in u if v is not None)
                per_ora.append(u[len(u) // 2] if u else default)
        for g in giorni:
            for h in range(24):
                if g[h] is None:
                    self.anomalia(campo, "mediana dell'ora")
                    g[h] = per_ora[h]
        return giorni

    def forecast(self, x) -> dict:
        ultimo = come_dict(self.mem.get("A_forecast"))
        if x is not None and not isinstance(x, dict):
            self.anomalia("forecast", "non è un oggetto")
        x = come_dict(x)
        out = dict(x)  # avvisi e altri testi restano come sono, non letti
        if "giorni" in x or "giorni" in ultimo:
            out["giorni"] = self.campo("forecast.giorni", x.get("giorni"), 1, 400, ultimo.get("giorni"), 1,
                                       intero=True)
        if "prezzi_eur_mwh" in x:
            out["prezzi_eur_mwh"] = self.griglia("forecast.prezzi_eur_mwh", x["prezzi_eur_mwh"], -5000.0, 1e5,
                                                 ultimo.get("prezzi_eur_mwh"), 100.0)
        if "indice_solare" in x:
            out["indice_solare"] = self.griglia("forecast.indice_solare", x["indice_solare"], 0.0, 2.0,
                                                ultimo.get("indice_solare"), 0.0)
        if "eventi" in x:
            ev = x["eventi"]
            if not isinstance(ev, list):
                self.anomalia("forecast.eventi", "vuota")
                out["eventi"] = []
            else:
                buoni = [e for e in ev if isinstance(e, dict) and isinstance(e.get("tipo"), str)]
                if len(buoni) != len(ev):
                    self.anomalia("forecast.eventi", "voci rotte tolte")
                puliti = []
                for e in buoni:
                    if "intensita" in e:
                        v = _num(e["intensita"], 0.0, 10.0)
                        if v is None:
                            self.anomalia("forecast.eventi.intensita", "default")
                            v = 0.5
                        e = {**e, "intensita": v}
                    puliti.append(e)
                out["eventi"] = puliti
        self.mem["A_forecast"] = {k: out[k] for k in ("giorni", "prezzi_eur_mwh", "indice_solare") if k in out}
        return out


def normalizza(obs: dict, ctx: dict | None = None) -> dict:
    """Osservazione con ogni blocco controllato e riparato (nuovo dict: obs non viene toccata).
    Le anomalie vanno in ctx["anomalie"] (lista di stringhe "campo: n (rimedio)")."""
    ctx = ctx if isinstance(ctx, dict) else {}
    lt = _Lettore(ctx)
    if not isinstance(obs, dict):
        lt.anomalia("osservazione", "non è un oggetto")
        obs = {}
    out = dict(obs)
    ms = come_dict(ctx.get("match_start"))
    u_tick = lt.mem.get("A_tick")
    out["tick"] = lt.campo("tick", obs.get("tick"), 0, 1e6, (u_tick + 1) if isinstance(u_tick, int) else None, 0,
                           intero=True)
    lt.mem["A_tick"] = out["tick"]
    if "n_ticks" in obs or ms.get("n_ticks") is not None:
        out["n_ticks"] = lt.campo("n_ticks", obs.get("n_ticks"), 1, 1e5,
                                  _num(ms.get("n_ticks"), 1, 1e5) or lt.mem.get("A_n_ticks"), max(out["tick"] + 1, 1),
                                  intero=True)
        lt.mem["A_n_ticks"] = out["n_ticks"]
    for k in ("tick_start", "tick_end", "match_id"):
        if k in obs and obs[k] is not None and not isinstance(obs[k], str):
            lt.anomalia(k, "tolto")
            out.pop(k)
    if "deadline_ms" in obs:
        out["deadline_ms"] = lt.campo("deadline_ms", obs.get("deadline_ms"), 0, 1e15, None, 0)
    out["limits"] = lt.limiti(obs.get("limits"))
    lmax = _num(out["limits"].get("listino_max_eur_kwh"), 0.0) or 1.0
    out["cer"] = lt.cer(obs.get("cer"), lmax)
    mk = obs.get("market")
    if mk is not None and not isinstance(mk, dict):
        lt.anomalia("market", "non è un oggetto")
    mk = come_dict(mk)
    out["market"] = {**mk, "cers": lt.cers(mk.get("cers"), lmax), "candidates": lt.candidati(mk.get("candidates"))}
    if "forecast" in obs or lt.mem.get("A_forecast"):
        out["forecast"] = lt.forecast(obs.get("forecast"))
    an = lt.anomalie()
    ctx["anomalie"] = an
    ctx["anomalie_n"] = sum(lt.conta.values())
    return out


def controlla(obs: dict, ctx: dict) -> list[str]:
    """Controlla e ripara l'osservazione SUL POSTO (stesso dict, contenuto normalizzato), così strategia e moduli
    chiamati dopo contesto.prepara leggono dati puliti senza cambiare le firme. Ritorna le anomalie (A4).
    agente.py salva l'osservazione grezza prima di chiamare contesto.prepara."""
    pulita = normalizza(obs, ctx)
    if isinstance(obs, dict):
        obs.clear()
        obs.update(pulita)
    return list(ctx.get("anomalie") or []) if isinstance(ctx, dict) else []


def limiti(obs: dict, ctx: dict) -> dict:
    """limits del turno uniti a quelli di match_start (A5): il turno vince, match_start riempie i buchi
    (permanenza_max_eur_mese manca nei turni) e tipi_candidato può stare in cima a match_start."""
    ms = come_dict(come_dict(ctx).get("match_start"))
    out = dict(come_dict(ms.get("limits")))
    if "tipi_candidato" not in out and isinstance(ms.get("tipi_candidato"), list):
        out["tipi_candidato"] = ms["tipi_candidato"]
    out.update({k: v for k, v in come_dict(come_dict(obs).get("limits")).items() if v is not None})
    return out
