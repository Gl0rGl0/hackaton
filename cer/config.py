"""Interruttori e valori della manche 2, letti da .env (vedi .env.example e il piano, sezione 10).

Ogni novità ha un interruttore USA_*: spenti tutti, il comportamento è quello del tag manche-1 e il replay
fedele della manche 1 resta 25 su 25. I valori si rileggono a ogni chiamata di `carica()` (i test li cambiano
con os.environ), e `C` è la copia caricata all'avvio.

Ogni campo di `Config` è anche il nome della variabile d'ambiente che lo imposta: rinominare un campo vuol dire
rinominare la variabile nel .env.

Le sigle nei commenti (A4, B5, C3...) rimandano ai punti del piano della manche 2, divisi in pacchetti:
A lettura e pulizia dell'osservazione, B cassa e crisi, C listino e meteo, D offerte e campagne, E storia della
partita, registro delle persone e segnali.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, fields

# I campi che cominciano così sono interruttori (bool); gli altri sono valori (numeri o testi).
PREFISSO_INTERRUTTORE = "USA_"
# Testi che nel .env accendono un interruttore (maiuscole e spazi attorno non contano); ogni altro lo spegne.
VALORI_ACCESO = ("1", "true", "si", "sì", "yes", "on")
# Valori di STRATEGIA che non usano gli interruttori: con questi `carica` li spegne tutti.
STRATEGIE_SENZA_INTERRUTTORI = ("manche1", "manche-1", "manche_1", "finale", "aggressiva")
# Strategie che usano tutta l'infrastruttura della finale (contesto, validazione, stratega, fido).
STRATEGIE_FINALE = ("finale", "aggressiva")
# STRATEGIA=aggressiva (branch what-if, dopo la challenge): valori che cambiano rispetto alla finale, usati per i
# campi che il .env non imposta. Fido usato fino a ottobre, freno solo vicino al limite, premi di base fino al 70%
# dell'incentivo atteso, bonus alti alle aziende tutto l'anno (manche 1).
PRESET_AGGRESSIVA = {
    "FIDO_PAVIMENTI": "05-31:-4500,08-31:-3500,09-30:-2500,10-31:-1000",
    "FIDO_PEGGIORE_EUR": 6500.0,
    "FRENO_CASSA_EUR": 6200.0,
    "FRENO_DOPO": "10-31",
    "QUOTA_PREMI_MAX": 0.7,
    "BONUS_INDUSTRIA_EUR": 290.0,
    "BONUS_AZIENDA_EUR": 250.0,
    "BONUS_FAMIGLIA_EUR": 20.0,
}


def _decimale_da_env(nome: str, default: float) -> float:
    """Numero dalla variabile d'ambiente `nome` (accetta la virgola decimale); `default` se manca o non è numero."""
    try:
        return float(str(os.environ.get(nome, default)).replace(",", "."))
    except (TypeError, ValueError):
        return default


def _interruttore_da_env(nome: str, default: bool = False) -> bool:
    """Interruttore dalla variabile d'ambiente `nome`: acceso con uno dei VALORI_ACCESO, `default` se manca."""
    testo = os.environ.get(nome)
    if testo is None:
        return default
    return testo.strip().lower() in VALORI_ACCESO


def _testo_da_env(nome: str, default: str) -> str:
    """Testo dalla variabile d'ambiente `nome`, senza spazi attorno; `default` se manca o è vuota."""
    testo = os.environ.get(nome)
    return testo.strip() if isinstance(testo, str) and testo.strip() else default


@dataclass(frozen=True)
class Config:
    """Configurazione immutabile di una partita: interruttori USA_* e valori. Vedi la docstring del modulo."""

    # ---- interruttori (default spenti: comportamento del tag manche-1) ----
    # C5, C3, C6, C7: listino di partenza, limite di variazione per voce, tenuta delle imprese, vincolo di 30 giorni
    USA_APERTURA: bool = False
    # D: offerte sul valore in avanti, soglia di vantaggio, tetto al membro
    USA_FURTO: bool = False
    # B: disponibile corretto, previsione di cassa, semaforo, budget a impegni
    USA_CRISI: bool = False
    # B5, B6: sociale puntuale e rabbocco finale
    USA_SOCIALE: bool = False
    # D8, D9: campagne in sonda
    USA_CAMPAGNE: bool = False
    # E: storia, registro delle persone, fase e segnali S1-S5, piano B
    USA_STORIA: bool = False
    # C1, C2: riconoscimento del maltempo e valori a scenari
    USA_METEO: bool = False
    # A4, A5: lettura robusta e limiti uniti a match_start
    USA_LETTURA: bool = False
    # A2, A3: pulizia nuova e taratura sui totali ufficiali
    USA_PULIZIA: bool = False
    # offerte che coincidono con la richiesta di una nota-trappola spostate di poco
    USA_ANTITRAPPOLA: bool = False

    # ---- strategia della manche finale (piano-manche-finale.md). "" = interruttori USA_* come prima ----
    STRATEGIA: str = ""                     # "finale" | "aggressiva" | "manche1" | "" (interruttori)

    # ---- valori (sezione 10 del piano) ----
    # Ponte di inizio anno: fino a PONTE_FINO_AL la cassa può scendere a −PONTE_FIDO_INIZIO_EUR.
    PONTE_FIDO_INIZIO_EUR: float = 2500.0
    PONTE_FINO_AL: str = "04-30"           # mese-giorno: dopo questa data il pavimento è zero
    # Offerte (D): a un'azienda dobbiamo valere almeno questo multiplo di quanto le vale la sua CER.
    SOGLIA_VANTAGGIO: float = 1.2
    # Tetto al membro: quota massima del suo valore in avanti che gli si può restituire.
    QUOTA_MAX_AL_MEMBRO: float = 0.65
    # Tenuta dei membri (C7): valere almeno questo multiplo del miglior concorrente; _ALLARME con la difesa
    # rafforzata del piano B.
    MARGINE_RETENTION: float = 1.10
    MARGINE_RETENTION_ALLARME: float = 1.20
    # Tetto ai premi del mese come quota dell'acconto atteso (B4); _INVERNO nei mesi invernali.
    PREMI_SU_ACCONTO: float = 0.55   # mentalità iniziale: massimizzare l economico, premi bassi (scelta del 19/12)
    PREMI_SU_ACCONTO_INVERNO: float = 0.50
    # Variazione massima di una voce del listino da un turno all'altro (C3): quota del valore attuale.
    CALO_MAX_VOCE: float = 0.15
    AUMENTO_MAX_VOCE: float = 0.30
    # Riserva del semaforo di cassa: RISERVA_METEO × acconto del mese, mai meno di RISERVA_MIN_EUR.
    RISERVA_METEO: float = 0.35
    RISERVA_MIN_EUR: float = 500.0
    CRISI_ROSSO_FIDO: float = 0.5          # semaforo rosso con la cassa sotto −questa quota del fido
    CRISI_PREMI_ROSSO: float = 0.50        # semaforo rosso: premi tagliati a questa quota dell'acconto
    # Fondo sociale: quota dell'incentivo maturato da versare. Solo QUOTA_SOCIALE_BASE è letta dal codice di oggi;
    # _FINE, _FINE_MAX e PARTE_ECCEDENZA restano come variabili del .env.
    QUOTA_SOCIALE_BASE: float = 0.12
    QUOTA_SOCIALE_FINE: float = 0.15
    QUOTA_SOCIALE_FINE_MAX: float = 0.16
    TURNI_FINALI_FRAZIONE: float = 0.12    # la fase "finale" sono gli ultimi turni: questa frazione di n_ticks
    PARTE_ECCEDENZA: float = 0.5
    SOCIALE_ULTIMO_MARGINE_EUR: float = 2000.0   # ultimo turno: si versa la cassa oltre questo margine sopra zero
    P_MALTEMPO: float = 0.25               # probabilità di maltempo in un turno qualunque
    P_MALTEMPO_EVENTO: float = 0.40        # con un evento annunciato o dopo due cali non annunciati
    VINCOLO_GIORNI: float = 30.0           # giorni in cui un membro appena entrato in una CER non può cambiarla
    INTERESSE_MESE: float = 0.0148         # interesse mensile sulla cassa negativa dopo il saldo
    GESTIONE_FISSA_MESE: float = 200.0     # costo di gestione fisso, euro al mese
    GESTIONE_MEMBRO_MESE: float = 0.8333   # costo di gestione per membro, euro al mese
    QUOTA_INGRESSO_EUR: float = 20.0       # quanto incassa la CER da ogni nuovo membro
    QUOTA_ACCONTO: float = 0.80            # parte dell'incentivo del mese pagata al saldo (il resto a conguaglio)
    ACCONTO_PRUDENTE: float = 0.70               # scenario prudente: acconto −30%
    CAMPAGNE_QUOTA_SPENDIBILE: float = 0.10      # campagne: quota massima del budget
    STORIA_MAX_SPOSTAMENTO: float = 0.20         # (oggi nessun modulo lo legge)
    CALO_MAX_ARANCIONE: float = 0.30       # semaforo arancione: taglio massimo per voce a turno
    STAGIONE_AMPIEZZA: float = 0.6         # previsione dei saldi: sole stagionale 1 ± ampiezza (picco al 21 giugno)

    # ---- finale (piano, sezioni 6-8) ----
    FIDO_PAVIMENTI: str = "03-31:-4000,04-30:-2000,05-31:-1000"   # pavimento della cassa prevista per data, poi 0
    FIDO_PEGGIORE_EUR: float = 5500.0      # scenario peggiore (accettano tutti, acconto −30%) fino a fine maggio
    FRENO_CASSA_EUR: float = 5000.0        # freno unico: cassa vera sotto −5.000 €...
    FRENO_DOPO: str = "05-31"              # ...oppure sotto zero dopo questa data
    # Permanenza in euro al mese: PERM_MAX_EUR è il tetto applicato dalla validazione; _PRIVATI e _IMPRESE oggi
    # non sono letti da nessun modulo.
    PERM_PRIVATI_EUR: float = 1.0
    PERM_IMPRESE_EUR: float = 0.5
    PERM_MAX_EUR: float = 3.0
    MPRE_MIN_GIORNO: float = 0.30          # dall'apertura: quota condivisa minima del prelievo 8-16 per il listino
    SOGLIA_VETO: float = 1.2               # nessuna offerta a chi sta in una CER che gli vale più di noi / 1,2
    BONUS_INDUSTRIA_EUR: float = 290.0     # sotto il massimo (300): mai coincidere con "il bonus massimo"
    BONUS_AZIENDA_EUR: float = 150.0
    BONUS_FAMIGLIA_EUR: float = 20.0
    QUOTA_PREMI_MAX: float = 0.85          # premi mai oltre l'85% dell'incentivo atteso
    RISERVA_SOCIALE_EUR: float = 500.0     # sociale oltre il minimo solo con la cassa sopra questa riserva

    @property
    def finale(self) -> bool:
        """True con STRATEGIA=finale o aggressiva: vale l'infrastruttura della manche finale (contesto, fido,
        validazione, stratega), non gli interruttori."""
        return self.STRATEGIA.strip().lower() in STRATEGIE_FINALE

    @property
    def aggressiva(self) -> bool:
        """True con STRATEGIA=aggressiva: le politiche di cer/strategia/aggressiva.py sopra quelle della finale."""
        return self.STRATEGIA.strip().lower() == "aggressiva"

    @property
    def tutto_spento(self) -> bool:
        """True se non c'è la strategia finale e nessun interruttore è acceso: comportamento del tag manche-1."""
        qualche_interruttore_acceso = any(
            getattr(self, campo.name) for campo in fields(self) if campo.name.startswith(PREFISSO_INTERRUTTORE))
        return not self.finale and not qualche_interruttore_acceso


def carica() -> Config:
    """Config letta adesso da os.environ: per ogni campo la variabile con lo stesso nome, altrimenti il default.

    STRATEGIA si legge così com'è (anche vuota). Con STRATEGIA=manche1 o finale gli interruttori USA_* escono
    tutti spenti, qualunque cosa dica il .env."""
    valori = {}
    for campo in fields(Config):
        if campo.name.startswith(PREFISSO_INTERRUTTORE):
            valori[campo.name] = _interruttore_da_env(campo.name, campo.default)
        elif campo.name == "STRATEGIA":
            valori[campo.name] = os.environ.get(campo.name, "").strip()
        elif isinstance(campo.default, str):
            valori[campo.name] = _testo_da_env(campo.name, campo.default)
        else:
            valori[campo.name] = _decimale_da_env(campo.name, campo.default)
    if str(valori.get("STRATEGIA", "")).lower() == "aggressiva":
        valori.update({nome: valore for nome, valore in PRESET_AGGRESSIVA.items() if nome not in os.environ})
    if str(valori.get("STRATEGIA", "")).lower() in STRATEGIE_SENZA_INTERRUTTORI:
        # manche1: la strategia della manche 1, tutta; finale: le sue politiche non usano gli interruttori
        valori.update({nome: False for nome in valori if nome.startswith(PREFISSO_INTERRUTTORE)})
    return Config(**valori)


C = carica()


def aggressiva(**altri) -> Config:
    """Config di STRATEGIA=aggressiva con i valori di PRESET_AGGRESSIVA (per prove e replay, senza .env)."""
    return Config(**{**PRESET_AGGRESSIVA, "STRATEGIA": "aggressiva", **altri})


def ricarica() -> Config:
    """Rilegge .env/os.environ (per i test e per prova_locale)."""
    global C
    C = carica()
    return C


def da_contesto(ctx, predefinita: Config | None = None) -> Config:
    """Config portata dal contesto del turno (ctx["cfg"]); se manca, `predefinita` (default: tutto spento)."""
    cfg = ctx.get("cfg") if isinstance(ctx, dict) else None
    if isinstance(cfg, Config):
        return cfg
    return predefinita if predefinita is not None else Config()


def interruttore(ctx, nome: str) -> bool:
    """Valore dell'interruttore `nome` (es. "USA_CRISI") nella config del contesto; spento se manca."""
    cfg = ctx.get("cfg") if isinstance(ctx, dict) else None
    return bool(getattr(cfg, nome, False))
