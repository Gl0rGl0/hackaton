"""Valore in avanti di un membro o di un candidato (piano, sezione 2a e pacchetto C punto 4).

Prima versione, subito usabile dal pacchetto D: tabella dell'incentivo lordo che un membro tipico di ogni tipo
porta in ogni mese dell'anno (stima sui profili orari della manche 1), scalata sulla taglia dichiarata del
candidato rispetto alla taglia tipica del suo tipo e integrata sui giorni che restano fino a fine partita.

Correzione leggera (seconda versione, ridotta): se si conosce la tariffa del periodo (incentivo maturato su
energia condivisa) la tabella si scala sulla tariffa, entro ±30%.

Nessun numero di scenario: le date di fine partita vengono dal calendario di match_start, altrimenti da
n_ticks × tick_days, altrimenti dal 31 dicembre dell'anno. Mai eccezioni: in caso di dati rotti torna zero.
"""
from __future__ import annotations

import calendar
import json
import math
from datetime import date, timedelta

from cer.comuni import come_dict, data
from cer.percorsi import RADICE

# Un periodo della partita: (primo giorno, ultimo giorno incluso).
Periodo = tuple[date, date]

# Incentivo lordo per mese (€, gennaio..dicembre) portato da un membro TIPICO di ogni tipo.
# Industria: ~5.200 € l'anno; presa a febbraio ne porta ~5.100, a maggio 4.200, a fine agosto 1.400,
# a fine ottobre 300 (piano, 2a). Le altre forme seguono la stagione: i consumatori diurni rendono da marzo,
# i produttori già d'inverno (tutta l'immissione invernale è condivisa).
_FORMA_CONSUMO = [100, 150, 300, 450, 700, 700, 700, 700, 550, 550, 150, 150]          # somma 5.200
_FORMA_PRODUZIONE = [180, 200, 230, 230, 210, 200, 200, 200, 220, 230, 200, 200]       # somma 2.500


def _scala_a_totale(forma: list[float], totale_eur: float) -> list[float]:
    """La forma mensile riscalata in modo che i dodici mesi sommino a totale_eur."""
    somma_forma = sum(forma)
    return [peso_mese * totale_eur / somma_forma for peso_mese in forma]


def _miscela(forma_a: list[float], forma_b: list[float], peso_a: float, totale_eur: float) -> list[float]:
    """Media pesata delle due forme (ognuna portata a somma 1; peso_a alla prima), riscalata a totale_eur."""
    somma_a, somma_b = sum(forma_a), sum(forma_b)
    forma_mista = [peso_a * mese_a / somma_a + (1 - peso_a) * mese_b / somma_b
                   for mese_a, mese_b in zip(forma_a, forma_b)]
    return _scala_a_totale(forma_mista, totale_eur)


# L'ultimo numero di ogni riga è l'incentivo lordo di un anno intero (€) del membro tipico di quel tipo;
# per i prosumer il numero prima è il peso della forma dei consumi nella miscela.
TABELLA_MESE = {
    "piccola_industria": _scala_a_totale(_FORMA_CONSUMO, 5200.0),
    "produttore_immissione_totale": _scala_a_totale(_FORMA_PRODUZIONE, 2500.0),
    "pmi_consumatrice": _scala_a_totale(_FORMA_CONSUMO, 1300.0),
    "pmi_prosumer": _miscela(_FORMA_CONSUMO, _FORMA_PRODUZIONE, 0.5, 750.0),
    "famiglia_consumatrice": _scala_a_totale(_FORMA_CONSUMO, 120.0),
    "famiglia_prosumer": _miscela(_FORMA_CONSUMO, _FORMA_PRODUZIONE, 0.4, 120.0),
}
_TABELLA_TIPO_SCONOSCIUTO = _scala_a_totale(_FORMA_CONSUMO, 120.0)  # tipo sconosciuto: come una famiglia

# Taglia DICHIARATA tipica (mediana dei candidati delle 4 partite registrate): kWp e consumo annuo in kWh.
TAGLIA_TIPICA = {
    "famiglia_consumatrice": (0.0, 2981.0),
    "famiglia_prosumer": (4.5, 3150.0),
    "pmi_consumatrice": (0.0, 18540.0),
    "pmi_prosumer": (31.0, 15446.0),
    "piccola_industria": (105.0, 158000.0),
    "produttore_immissione_totale": (22.5, 0.0),
}
# Consumo reale su dichiarato, per tipo (piano, 2a). Serve a confrontare una taglia dichiarata con una misurata
# (profilo["misurato"]=True): la taglia tipica è dichiarata, quindi un profilo misurato si riporta al dichiarato.
SCONTO_DICHIARAZIONI = {
    "famiglia_consumatrice": 0.91, "pmi_consumatrice": 0.99, "piccola_industria": 0.81,
    "famiglia_prosumer": 0.55, "pmi_prosumer": 0.37, "produttore_immissione_totale": 0.8,
}
SCONTO_DICHIARAZIONI_ALTRO = 0.8     # consumo reale su dichiarato per un tipo che non è in tabella
# sconti letti da costanti_apprese.json: si accettano solo valori plausibili, fra questi due estremi
SCONTO_APPRESO_MIN, SCONTO_APPRESO_MAX = 0.2, 1.5
# quanto del valore viene dai consumi (il resto dall'impianto) per tipo
PESO_CONSUMO = {
    "famiglia_consumatrice": 1.0, "pmi_consumatrice": 1.0, "piccola_industria": 1.0,
    "famiglia_prosumer": 0.4, "pmi_prosumer": 0.5, "produttore_immissione_totale": 0.0,
}
RAPPORTO_MIN, RAPPORTO_MAX = 0.2, 4.0
# impianti: rendimento meno che proporzionale (oltre una certa taglia l'immissione non trova consumo)
ESPONENTE_TAGLIA_IMPIANTO = 0.8
# Produzione fotovoltaica relativa per mese (gennaio..dicembre): proietta sul resto dell'anno i premi pagati
# sull'immissione, che d'estate è circa tre volte quella d'inverno.
FORMA_SOLE = [0.45, 0.6, 0.85, 1.05, 1.25, 1.35, 1.4, 1.25, 1.0, 0.75, 0.5, 0.4]
TARIFFA_TABELLA = 0.19       # tariffa media (€/kWh) su cui è stimata la tabella
CORREZIONE_TARIFFA = (0.7, 1.3)
GIORNI_PERIODO_DI_RISERVA = 15   # durata dei periodi inventati quando non si sa nulla del calendario


def _sconto_plausibile(tipo, sconto) -> bool:
    """Vero se la coppia letta dal file è un tipo (testo) con uno sconto numerico dentro gli estremi ammessi."""
    if not isinstance(tipo, str) or not isinstance(sconto, (int, float)) or isinstance(sconto, bool):
        return False
    return SCONTO_APPRESO_MIN <= float(sconto) <= SCONTO_APPRESO_MAX


def _sconti_appresi() -> dict[str, float]:
    """Valori facoltativi da costanti_apprese.json (pacchetto E): solo lo sconto sulle dichiarazioni."""
    try:
        contenuto = json.loads((RADICE / "costanti_apprese.json").read_text())
        sconti = contenuto.get("sconto_dichiarazioni") if isinstance(contenuto, dict) else None
        if isinstance(sconti, dict):
            return {tipo: float(sconto) for tipo, sconto in sconti.items() if _sconto_plausibile(tipo, sconto)}
    except Exception:  # noqa: BLE001
        pass
    return {}


_SCONTI_APPRESI = _sconti_appresi()


def _numero_finito(grezzo, default: float = 0.0) -> float:
    """Il valore come numero finito (anche negativo); default per bool, testo non numerico, NaN e infiniti."""
    if isinstance(grezzo, bool):
        return default
    try:
        numero_letto = float(grezzo)
    except (TypeError, ValueError):
        return default
    return numero_letto if math.isfinite(numero_letto) else default


# ------------------------------------------------------------------ calendario

def _periodi_del_calendario(match_start: dict) -> list[Periodo]:
    """I periodi scritti nel calendario di match_start, in ordine di data; le righe illeggibili si saltano."""
    periodi_letti: list[Periodo] = []
    for riga in match_start.get("calendar") or []:
        riga = come_dict(riga)
        inizio, fine = data(riga.get("from")), data(riga.get("to"))
        if inizio and fine and fine >= inizio:
            periodi_letti.append((inizio, fine))
    periodi_letti.sort()
    return periodi_letti


def _periodi_ricostruiti(ctx: dict, match_start: dict, dal: date | None) -> list[Periodo]:
    """Senza calendario: n_ticks periodi di tick_days giorni contati dal turno corrente; se mancano anche quelli,
    passi da GIORNI_PERIODO_DI_RISERVA giorni da `dal` fino al 31 dicembre."""
    inizio_turno = data(ctx.get("tick_start")) or dal
    numero_turni = int(_numero_finito(match_start.get("n_ticks") or ctx.get("n_ticks"), 0))
    giorni_per_turno = int(_numero_finito(match_start.get("tick_days") or ctx.get("tick_days"), 0))
    if inizio_turno and numero_turni > 0 and giorni_per_turno > 0:
        turno_corrente = int(_numero_finito(ctx.get("tick"), 0))
        inizio_partita = inizio_turno - timedelta(days=giorni_per_turno * turno_corrente)
        return [(inizio_partita + timedelta(days=giorni_per_turno * turno),
                 inizio_partita + timedelta(days=giorni_per_turno * (turno + 1) - 1))
                for turno in range(numero_turni)]
    periodi_di_riserva: list[Periodo] = []
    if dal:
        fine_anno, inizio = date(dal.year, 12, 31), dal
        while inizio <= fine_anno:
            fine = min(inizio + timedelta(days=GIORNI_PERIODO_DI_RISERVA - 1), fine_anno)
            periodi_di_riserva.append((inizio, fine))
            inizio = fine + timedelta(days=1)
    return periodi_di_riserva


def periodi(ctx: dict | None, dal: date | None = None) -> list[Periodo]:
    """Periodi (inizio, fine inclusa) della partita che finiscono da `dal` in poi; il primo è tagliato a `dal`.
    Fonte: calendario di match_start; poi n_ticks × tick_days da tick_start; poi passi da 15 giorni fino al 31/12."""
    ctx = come_dict(ctx)
    match_start = come_dict(ctx.get("match_start"))
    periodi_partita = _periodi_del_calendario(match_start)
    if not periodi_partita:
        periodi_partita = _periodi_ricostruiti(ctx, match_start, dal)
    if dal is None:
        return periodi_partita
    return [(max(inizio, dal), fine) for inizio, fine in periodi_partita if fine >= dal]


def fine_partita(ctx: dict | None, dal: date | None = None) -> date | None:
    """Ultimo giorno della partita (fine dell'ultimo periodo di `periodi`), None se non si riesce a saperlo."""
    periodi_rimasti = periodi(ctx, dal)
    return periodi_rimasti[-1][1] if periodi_rimasti else None


def _somma_mensile_tra(valori_mese: list[float], primo_giorno: date, ultimo_giorno: date) -> float:
    """Somma della tabella mensile sui giorni da primo_giorno a ultimo_giorno inclusi: di ogni mese toccato conta
    la quota giornaliera (valore del mese diviso i suoi giorni) per i giorni che cadono nell'intervallo."""
    totale, giorno = 0.0, primo_giorno
    while giorno <= ultimo_giorno:
        giorni_del_mese = calendar.monthrange(giorno.year, giorno.month)[1]
        fine_mese = date(giorno.year, giorno.month, giorni_del_mese)
        ultimo_nel_mese = min(ultimo_giorno, fine_mese)
        totale += valori_mese[giorno.month - 1] * ((ultimo_nel_mese - giorno).days + 1) / giorni_del_mese
        giorno = ultimo_nel_mese + timedelta(days=1)
    return totale


# ------------------------------------------------------------------ taglia

def rapporto_taglia(profilo: dict) -> float:
    """Taglia del profilo rispetto al tipico del suo tipo, fra RAPPORTO_MIN e RAPPORTO_MAX (0 se il profilo non
    porta valore certo). È la media, pesata con PESO_CONSUMO, del rapporto sui consumi e di quello sull'impianto."""
    profilo = come_dict(profilo)
    tipo = str(profilo.get("tipo"))
    kwp_tipico, consumo_tipico_kwh = TAGLIA_TIPICA.get(tipo, (0.0, 0.0))
    sconto = _SCONTI_APPRESI.get(tipo, SCONTO_DICHIARAZIONI.get(tipo, SCONTO_DICHIARAZIONI_ALTRO))
    kwp = max(0.0, _numero_finito(profilo.get("kwp")))
    consumo_kwh = max(0.0, _numero_finito(profilo.get("consumo_kwh")))
    if profilo.get("misurato"):  # consumo misurato: lo si riporta al dichiarato equivalente
        consumo_kwh = consumo_kwh / sconto if sconto > 0 else consumo_kwh
    peso_consumo = PESO_CONSUMO.get(tipo, 1.0)

    if consumo_tipico_kwh > 0:
        rapporto_consumo = consumo_kwh / consumo_tipico_kwh
    else:
        rapporto_consumo = 1.0 if peso_consumo > 0 else 0.0
    # impianti: rendimento meno che proporzionale (oltre una certa taglia l'immissione non trova consumo)
    if kwp_tipico > 0 and kwp > 0:
        rapporto_impianto = (kwp / kwp_tipico) ** ESPONENTE_TAGLIA_IMPIANTO
    else:
        rapporto_impianto = 0.0 if kwp_tipico > 0 else 1.0

    if peso_consumo >= 1.0 and consumo_tipico_kwh > 0 and consumo_kwh <= 0:
        return 0.0  # consumatore senza consumo dichiarato: nessun valore certo
    rapporto = peso_consumo * rapporto_consumo + (1 - peso_consumo) * rapporto_impianto
    if rapporto <= 0:
        return 0.0
    return min(max(rapporto, RAPPORTO_MIN), RAPPORTO_MAX)


def sole_resto(dal, fine, giorni_turno: float) -> float:
    """Produzione dei giorni da `dal` a `fine` divisa per quella di un turno di `giorni_turno` giorni nel mese
    di `dal`: moltiplica i premi sull'immissione del turno per avere quelli del resto della partita.
    Con date illeggibili o invertite torna 1."""
    primo_giorno, ultimo_giorno = data(dal), data(fine)
    if not primo_giorno or not ultimo_giorno or ultimo_giorno < primo_giorno or giorni_turno <= 0:
        return 1.0
    produzione_turno = FORMA_SOLE[primo_giorno.month - 1] * giorni_turno
    produzione_per_mese = [sole_del_mese * calendar.monthrange(primo_giorno.year, indice_mese + 1)[1]
                           for indice_mese, sole_del_mese in enumerate(FORMA_SOLE)]
    if produzione_turno > 0:
        return _somma_mensile_tra(produzione_per_mese, primo_giorno, ultimo_giorno) / produzione_turno
    return 1.0


def _tariffa_nota(profilo: dict, ctx: dict) -> float:
    """Tariffa del periodo (€/kWh) scritta nel profilo o, se manca, nel contesto; 0 se non si conosce."""
    return _numero_finito(profilo.get("tariffa"), 0.0) or _numero_finito(ctx.get("tariffa"), 0.0)


def _correzione_tariffa(profilo: dict, ctx: dict) -> float:
    """Fattore che porta la tabella (stimata a TARIFFA_TABELLA) alla tariffa nota, entro CORREZIONE_TARIFFA."""
    tariffa = _tariffa_nota(come_dict(profilo), come_dict(ctx))
    if tariffa <= 0:
        return 1.0
    correzione_min, correzione_max = CORREZIONE_TARIFFA
    return min(max(tariffa / TARIFFA_TABELLA, correzione_min), correzione_max)


# ------------------------------------------------------------------ valore

def in_avanti(profilo: dict, ctx: dict) -> dict:
    """profilo: {"tipo", "kwp", "consumo_kwh", "batteria_kwh"} (valori dichiarati o misurati) e facoltativi
    "dal" (data da cui conta il valore, default ctx["tick_start"] o il primo periodo), "al" (data di fine),
    "misurato" (consumo misurato invece che dichiarato), "tariffa" (€/kWh del periodo).
    Ritorna {"incentivo_eur": incentivo lordo atteso nel resto dell'anno, "per_periodo": [eur per turno rimasto],
             "kwh_condivisi": kwh nel resto dell'anno}."""
    nessun_valore = {"incentivo_eur": 0.0, "per_periodo": [], "kwh_condivisi": 0.0}
    try:
        profilo, ctx = come_dict(profilo), come_dict(ctx)
        tipo = str(profilo.get("tipo"))
        incentivo_per_mese = TABELLA_MESE.get(tipo, _TABELLA_TIPO_SCONOSCIUTO)
        dal = data(profilo.get("dal")) or data(ctx.get("tick_start"))
        periodi_rimasti = periodi(ctx, dal)
        if not periodi_rimasti:
            return nessun_valore
        al = data(profilo.get("al"))
        if al:
            periodi_rimasti = [(inizio, min(fine, al)) for inizio, fine in periodi_rimasti if inizio <= al]
        fattore = rapporto_taglia(profilo) * _correzione_tariffa(profilo, ctx)
        per_periodo = [round(_somma_mensile_tra(incentivo_per_mese, inizio, fine) * fattore, 2)
                       for inizio, fine in periodi_rimasti]
        incentivo_eur = sum(per_periodo)
        tariffa = _tariffa_nota(profilo, ctx) or TARIFFA_TABELLA
        return {"incentivo_eur": round(incentivo_eur, 2), "per_periodo": per_periodo,
                "kwh_condivisi": round(incentivo_eur / tariffa, 1) if tariffa > 0 else 0.0}
    except Exception:  # noqa: BLE001  (il valore non deve mai far perdere il turno)
        return nessun_valore


def tipico(tipo: str, ctx: dict, dal=None) -> dict:
    """Valore in avanti di un membro di taglia tipica del tipo (usato dalle campagne); stesso risultato di
    in_avanti, contato da `dal` (o dal turno corrente se manca)."""
    kwp_tipico, consumo_tipico_kwh = TAGLIA_TIPICA.get(tipo, (0.0, 0.0))
    return in_avanti({"tipo": tipo, "kwp": kwp_tipico, "consumo_kwh": consumo_tipico_kwh, "dal": dal}, ctx)
