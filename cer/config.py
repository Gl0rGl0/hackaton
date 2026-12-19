"""Interruttori e valori della manche 2, letti da .env (vedi .env.example e il piano, sezione 10).

Ogni novità ha un interruttore USA_*: spenti tutti, il comportamento è quello del tag manche-1 e il replay
fedele della manche 1 resta 25 su 25. I valori si rileggono a ogni chiamata di `carica()` (i test li cambiano
con os.environ), e `C` è la copia caricata all'avvio.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, fields


def _f(nome: str, default: float) -> float:
    try:
        return float(str(os.environ.get(nome, default)).replace(",", "."))
    except (TypeError, ValueError):
        return default


def _b(nome: str, default: bool = False) -> bool:
    v = os.environ.get(nome)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "si", "sì", "yes", "on")


def _s(nome: str, default: str) -> str:
    v = os.environ.get(nome)
    return v.strip() if isinstance(v, str) and v.strip() else default


@dataclass(frozen=True)
class Config:
    # ---- interruttori (default spenti: comportamento del tag manche-1) ----
    USA_APERTURA: bool = False   # C5/C3/C6/C7: listino di partenza, limite per voce, tenuta imprese, vincolo 30 gg
    USA_FURTO: bool = False      # D: offerte sul valore in avanti, soglia di vantaggio, tetto al membro
    USA_CRISI: bool = False      # B: disponibile corretto, previsione di cassa, semaforo, budget a impegni
    USA_SOCIALE: bool = False    # B5/B6: sociale puntuale e rabbocco finale
    USA_CAMPAGNE: bool = False   # D8/D9: campagne in sonda
    USA_STORIA: bool = False     # E: storia, registro persone, fase e segnali S1-S5, piano B
    USA_METEO: bool = False      # C1/C2: riconoscimento del maltempo e valori a scenari
    USA_LETTURA: bool = False    # A4/A5: lettura robusta e limiti uniti a match_start
    USA_PULIZIA: bool = False    # A2/A3: pulizia nuova e taratura sui totali ufficiali
    USA_ANTITRAPPOLA: bool = False  # offerte che coincidono con la richiesta di una nota-trappola spostate di poco
    USA_CONDIVISIONE: bool = False  # strategia "condivisione": pavimento di mercato, equilibrio, mantenimento, sopravvivenza

    # ---- valori (sezione 10 del piano) ----
    PONTE_FIDO_INIZIO_EUR: float = 2500.0
    PONTE_FINO_AL: str = "04-30"           # mese-giorno: dopo questa data il pavimento è zero
    SOGLIA_VANTAGGIO: float = 1.2
    QUOTA_MAX_AL_MEMBRO: float = 0.65
    MARGINE_RETENTION: float = 1.10
    MARGINE_RETENTION_ALLARME: float = 1.20
    PREMI_SU_ACCONTO: float = 0.55   # mentalità iniziale: massimizzare l economico, premi bassi (scelta del 19/12)
    PREMI_SU_ACCONTO_INVERNO: float = 0.50
    CALO_MAX_VOCE: float = 0.15
    AUMENTO_MAX_VOCE: float = 0.30
    RISERVA_METEO: float = 0.35
    RISERVA_MIN_EUR: float = 500.0
    CRISI_ROSSO_FIDO: float = 0.5
    CRISI_PREMI_ROSSO: float = 0.50
    QUOTA_SOCIALE_BASE: float = 0.12
    QUOTA_SOCIALE_FINE: float = 0.15
    QUOTA_SOCIALE_FINE_MAX: float = 0.16
    TURNI_FINALI_FRAZIONE: float = 0.12
    PARTE_ECCEDENZA: float = 0.5
    SOCIALE_ULTIMO_MARGINE_EUR: float = 2000.0   # ultimo turno: si versa la cassa oltre questo margine sopra zero
    P_MALTEMPO: float = 0.25
    P_MALTEMPO_EVENTO: float = 0.40
    VINCOLO_GIORNI: float = 30.0
    INTERESSE_MESE: float = 0.0148
    GESTIONE_FISSA_MESE: float = 200.0
    GESTIONE_MEMBRO_MESE: float = 0.8333
    QUOTA_INGRESSO_EUR: float = 20.0
    QUOTA_ACCONTO: float = 0.80
    ACCONTO_PRUDENTE: float = 0.70               # scenario prudente: acconto −30%
    CAMPAGNE_QUOTA_SPENDIBILE: float = 0.10
    STORIA_MAX_SPOSTAMENTO: float = 0.20
    CALO_MAX_ARANCIONE: float = 0.30       # semaforo arancione: taglio massimo per voce a turno
    STAGIONE_AMPIEZZA: float = 0.6         # previsione dei saldi: sole stagionale 1 ± ampiezza (picco al 21 giugno)
    # ---- strategia condivisione (USA_CONDIVISIONE) ----
    PAVIMENTO_MERCATO: float = 1.0         # ogni voce >= questa frazione della media delle altre CER (Gemini 0,8-1,3)
    M_MINIMA_PAVIMENTO: float = 0.05       # fasce dove la nostra energia non si condivide: niente pavimento
    GUARDIA_FIDO: float = 0.3              # cassa sotto -GUARDIA_FIDO x fido: sopravvivenza, niente pavimento
    EQUILIBRIO_MIN: float = 0.75           # immessa/prelevata nelle ore di sole: sotto servono produttori
    EQUILIBRIO_MAX: float = 1.3            # sopra servono consumatori; in mezzo il mix è giusto (via di mezzo)
    SOGLIA_SCALA_EUR: float = 3000.0       # cassa sopra questa soglia: si può crescere anche col mix giusto
    PAVIMENTO_MANTENIMENTO: float = 1.15   # mantenimento: voci preziose a questa frazione della media di mercato
    M_PREZIOSA: float = 0.30               # quota condivisa marginale oltre cui una fascia è preziosa
    QUOTA_OFFERTE_MANTENIMENTO: float = 0.3
    QUOTA_OFFERTE_SOPRAVVIVENZA: float = 0.1

    @property
    def tutto_spento(self) -> bool:
        return not any(getattr(self, f.name) for f in fields(self) if f.name.startswith("USA_"))


def carica() -> Config:
    kw = {}
    for f in fields(Config):
        if f.name.startswith("USA_"):
            kw[f.name] = _b(f.name, f.default)
        elif isinstance(f.default, str):
            kw[f.name] = _s(f.name, f.default)
        else:
            kw[f.name] = _f(f.name, f.default)
    return Config(**kw)


C = carica()


def ricarica() -> Config:
    """Rilegge .env/os.environ (per i test e per prova_locale)."""
    global C
    C = carica()
    return C


def da_contesto(ctx, predefinita: Config | None = None) -> Config:
    """Config portata dal contesto del turno (ctx["cfg"]); se manca, `predefinita` (default: tutto spento)."""
    c = ctx.get("cfg") if isinstance(ctx, dict) else None
    if isinstance(c, Config):
        return c
    return predefinita if predefinita is not None else Config()


def interruttore(ctx, nome: str) -> bool:
    """Valore dell'interruttore `nome` (es. "USA_CRISI") nella config del contesto; spento se manca."""
    c = ctx.get("cfg") if isinstance(ctx, dict) else None
    return bool(getattr(c, nome, False))
