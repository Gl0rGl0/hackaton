"""Ultima barriera prima dell'invio: la decisione viene ricostruita da zero e rispetta sempre i limits dell'arena
e la cassa. Qualunque cosa arrivi (strategia, Gemini, dati sporchi) esce una decisione valida; le correzioni
fatte finiscono nella lista `note` (poi nel diario)."""
from __future__ import annotations

import math
from dataclasses import dataclass

from cer.cassa.comune import FIDO_SE_MANCA_EUR, cassa_eur, ultimo_turno
from cer.cassa.disponibile import disponibile
from cer.comuni import CATEGORIE, FASCE, come_dict, come_lista, candidati, limite, numero
from cer.config import da_contesto, interruttore
from cer.sicurezza.trappole import SCARTO_TRAPPOLA, richieste_trappola, testi_sociale
from cer.sociale.minimo import sociale_minimo

# Permanenza massima, in euro al mese, quando l'osservazione non dà il limite.
# Nelle osservazioni della prova questo limite mancava (c'era solo in match_start, 20 €/mese): in sua assenza si
# ammette solo un valore piccolo, già usato dai bot (0,40).
PERMANENZA_MAX_SE_MANCA = 0.5
# Manche finale: tetto alla permanenza se PERM_MAX_EUR della config non si legge.
PERMANENZA_MAX_FINALE_SE_MANCA = 3.0
# Quota d'ingresso, in euro, se QUOTA_INGRESSO_EUR non è nella config.
QUOTA_INGRESSO_SE_MANCA_EUR = 20.0
# Un'offerta entro la quota d'ingresso non consuma budget finché la cassa sta sopra −questa quota del fido.
QUOTA_FIDO_PER_OFFERTE_GRATIS = 0.9
# Livelli del semaforo di cassa in cui si fanno solo offerte entro la quota d'ingresso.
LIVELLI_DI_CRISI = ("arancione", "rosso")

# Le due voci del listino di ogni categoria e le due quote di permanenza della decisione.
CANALI = ("immissione", "prelievo")
CHIAVI_PERMANENZA = ("non_impresa_eur_mese", "impresa_eur_mese")
CIFRE_LISTINO = 4            # decimali dei prezzi del listino, in €/kWh
ID_IN_NOTA_MAX_CARATTERI = 20   # di un id o di un tipo scartato la nota riporta solo l'inizio

# Estremi entro cui si leggono i valori, solo per scartare quelli assurdi.
SPESA_LETTA_MAX_EUR = 1e7
PERMANENZA_LETTA_MAX_EUR = 1e4
LISTINO_LETTO_MAX_EUR_KWH = 10.0
BONUS_LETTO_MAX_EUR = 1e6
CONTATTI_LETTI_MAX = 1e6
PUNTATA_LETTA_MAX_EUR = 1e4

# ---- anti-coincidenza (vedi anti_massimo) ----
# Una leva che esce al suo massimo si sposta di questa frazione verso il basso.
SCARTO_MASSIMO = 0.03
# Una leva è "al massimo" da qui in su: massimo × (1 − tolleranza), per assorbire gli arrotondamenti.
TOLLERANZA_MASSIMO = 1e-6
# Il sociale non supera mai questa quota della cassa (salvo il rabbocco dell'ultimo turno)...
SOCIALE_SU_CASSA_MAX = 0.85
# ...e questa quando un testo vicino parla di cassa o di sociale.
SOCIALE_SU_CASSA_TESTO = 0.6
# Un testo su cassa o sociale vale per il suo turno e per questi turni dopo.
TURNI_TESTO_SOCIALE = 2


# ------------------------------------------------------------------ listino e permanenza

def _serie(valori, massimo: float) -> list[float]:
    """Una voce del listino come FASCE prezzi fra zero e `massimo` (zeri dove mancano)."""
    lunga_giusta = (come_lista(valori) + [0.0] * FASCE)[:FASCE]
    return [round(numero(valore, 0.0, massimo), CIFRE_LISTINO) for valore in lunga_giusta]


def _listino(proposto, massimo: float) -> dict:
    """Listino completo ({categoria: {"immissione": [...], "prelievo": [...]}}) con ogni prezzo entro `massimo`."""
    listino = {}
    for categoria in CATEGORIE:
        voci = come_dict(come_dict(proposto).get(categoria))
        listino[categoria] = {canale: _serie(voci.get(canale), massimo) for canale in CANALI}
    return listino


def _permanenza_max_finale(obs: dict, ctx: dict | None) -> float:
    """Manche finale: limite della permanenza dal turno, altrimenti da match_start, mai oltre PERM_MAX_EUR."""
    cfg = da_contesto(ctx)
    limite_arena = come_dict(obs.get("limits")).get("permanenza_max_eur_mese")
    if limite_arena is None:
        limite_arena = come_dict(come_dict(ctx).get("limiti")).get("permanenza_max_eur_mese")
    if limite_arena is None:
        limiti_match_start = come_dict(come_dict(come_dict(ctx).get("match_start")).get("limits"))
        limite_arena = limiti_match_start.get("permanenza_max_eur_mese")
    if limite_arena is not None:
        permanenza_max = numero(limite_arena, 0.0, PERMANENZA_LETTA_MAX_EUR, PERMANENZA_MAX_SE_MANCA)
    else:
        permanenza_max = PERMANENZA_MAX_SE_MANCA
    tetto_config = numero(cfg.PERM_MAX_EUR, 0.0, PERMANENZA_LETTA_MAX_EUR, PERMANENZA_MAX_FINALE_SE_MANCA)
    return min(permanenza_max, tetto_config)


def _listino_e_permanenza(decisione: dict, obs: dict, note: list[str], ctx: dict | None = None) -> dict:
    """Inizio della decisione valida: listino e permanenza riportati dentro i limiti dell'arena."""
    listino_max = numero(limite(obs, "listino_max_eur_kwh", 0.0))
    permanenza_max = numero(limite(obs, "permanenza_max_eur_mese", PERMANENZA_MAX_SE_MANCA))
    if da_contesto(ctx).finale:
        permanenza_max = _permanenza_max_finale(obs, ctx)
    permanenza = come_dict(decisione.get("permanenza"))
    valida_fin_qui = {
        "listino": _listino(decisione.get("listino"), listino_max),
        "permanenza": {chiave: round(numero(permanenza.get(chiave), 0.0, permanenza_max), 2)
                       for chiave in CHIAVI_PERMANENZA},
    }
    if valida_fin_qui["listino"] != decisione.get("listino"):
        note.append(f"listino corretto (tetto {listino_max} €/kWh)")
    return valida_fin_qui


# ------------------------------------------------------------------ budget

@dataclass
class _Budget:
    """Due budget che scendono insieme: `con_rosso` ammette il pavimento negativo (bonus e listino),
    `senza_rosso` no (sociale oltre il minimo e campagne). Senza USA_CRISI coincidono."""
    con_rosso: float
    senza_rosso: float

    @classmethod
    def finale(cls, decisione: dict, obs: dict, ctx: dict) -> _Budget:
        """Manche finale: i bonus entro il margine dello scenario peggiore (cassa/fido.py), il sociale entro la
        cassa vera. Senza il conto della strategia nessun bonus oltre la quota d'ingresso."""
        conto_strategia = come_dict(come_dict(ctx).get("finale"))
        sociale_eur = numero(decisione.get("sociale_eur"), 0.0, SPESA_LETTA_MAX_EUR)
        cassa = cassa_eur(obs)
        con_rosso = numero(conto_strategia.get("budget_peggiore"), 0.0, SPESA_LETTA_MAX_EUR) + sociale_eur
        senza_rosso = max(cassa, 0.0) + sociale_minimo(obs)
        return cls(con_rosso, senza_rosso)

    @classmethod
    def del_turno(cls, obs: dict, ctx: dict | None, crisi: bool) -> _Budget:
        """Manche 1 e 2: il disponibile del turno (cassa/disponibile.py); `crisi` = USA_CRISI acceso."""
        con_rosso = disponibile(obs, ctx if crisi else None)
        senza_rosso = disponibile(obs, ctx, rosso=False) if crisi else con_rosso
        if crisi:  # con USA_CRISI lo spendibile è già al netto del minimo legale del sociale
            minimo = sociale_minimo(obs)
            con_rosso += minimo
            senza_rosso += minimo
        return cls(con_rosso, senza_rosso)

    @property
    def stretto(self) -> float:
        """Il più piccolo dei due budget: quello che vale per sociale e campagne."""
        return min(self.con_rosso, self.senza_rosso)

    def spendi(self, eur: float) -> None:
        """Toglie una spesa da tutti e due i budget."""
        self.con_rosso -= eur
        self.senza_rosso -= eur


# ------------------------------------------------------------------ sociale

def _sociale(decisione: dict, obs: dict, budget: _Budget, note: list[str]) -> float:
    """Il minimo legale passa sempre, prima di offerte e campagne; oltre, solo entro il budget senza rosso."""
    minimo = sociale_minimo(obs)
    sociale_eur = numero(decisione.get("sociale_eur"))
    tetto = max(budget.stretto, minimo)
    if sociale_eur > tetto:
        note.append(f"sociale ridotto da {sociale_eur:.2f} a {tetto:.2f}")
        sociale_eur = tetto
    budget.spendi(sociale_eur)
    return round(sociale_eur, 2)


# ------------------------------------------------------------------ offerte

@dataclass(frozen=True)
class _RegoleQuotaIngresso:
    """Come trattare i bonus rispetto alla quota d'ingresso che il nuovo membro paga alla CER.

    Valgono con USA_CRISI e nella manche finale (`attive`); altrimenti ogni bonus consuma budget e basta."""
    attive: bool
    quota_ingresso_eur: float
    solo_entro_la_quota: bool   # semaforo arancione/rosso, o freno della finale: niente bonus oltre la quota
    fido_regge: bool            # la cassa è ancora lontana dal fondo del fido

    def limita(self, bonus_eur: float) -> float:
        """In crisi il bonus scende alla quota d'ingresso: solo offerte che si pagano da sole."""
        if self.attive and self.solo_entro_la_quota and bonus_eur > self.quota_ingresso_eur:
            return round(min(bonus_eur, self.quota_ingresso_eur), 2)
        return bonus_eur

    def si_paga_da_sola(self, bonus_eur: float) -> bool:
        """Un'offerta entro la quota d'ingresso si paga da sola: non consuma budget (finché il fido regge)."""
        return self.attive and self.fido_regge and bonus_eur <= self.quota_ingresso_eur


def _regole_quota_ingresso(obs: dict, ctx: dict | None, crisi: bool) -> _RegoleQuotaIngresso:
    """Regole della quota d'ingresso per questo turno. Nella manche finale sono le stesse di USA_CRISI, col freno
    al posto del semaforo: freno = solo bonus entro la quota d'ingresso, che si pagano da soli."""
    finale = da_contesto(ctx).finale
    if not finale and not crisi:
        return _RegoleQuotaIngresso(attive=False, quota_ingresso_eur=0.0, solo_entro_la_quota=False, fido_regge=True)
    cfg = ctx["cfg"]
    quota_ingresso_eur = numero(getattr(cfg, "QUOTA_INGRESSO_EUR", QUOTA_INGRESSO_SE_MANCA_EUR))
    if finale:
        solo_entro_la_quota = bool(come_dict(ctx.get("finale")).get("freno", True))
    else:
        solo_entro_la_quota = come_dict(ctx.get("semaforo")).get("livello") in LIVELLI_DI_CRISI
    cassa_ora = numero(come_dict(obs.get("cer")).get("cash_cents"), -math.inf) / 100
    fido_regge = cassa_ora > -QUOTA_FIDO_PER_OFFERTE_GRATIS * numero(limite(obs, "fido_eur", FIDO_SE_MANCA_EUR))
    return _RegoleQuotaIngresso(attive=True, quota_ingresso_eur=quota_ingresso_eur,
                                solo_entro_la_quota=solo_entro_la_quota, fido_regge=fido_regge)


def _lontano_dalla_richiesta(candidato_id, bonus_eur: float, richieste: dict, note: list[str]) -> float:
    """L'offerta la decide il nostro calcolo; se coincide con quanto chiede la nota-trappola del candidato (o la
    supera) la spostiamo di poco sotto la richiesta."""
    if candidato_id in richieste and bonus_eur >= richieste[candidato_id] * (1 - SCARTO_TRAPPOLA):
        bonus_eur = round(richieste[candidato_id] * (1 - 2 * SCARTO_TRAPPOLA), 2)
        note.append(f"offerta {candidato_id} spostata: coincideva con la richiesta della nota")
    return bonus_eur


def _gia_presente(voci: list[dict], chiave: str, valore) -> bool:
    """True se fra le voci già accettate ce n'è una con lo stesso candidato (o lo stesso tipo di campagna)."""
    return any(voce[chiave] == valore for voce in voci)


def _offerte(decisione: dict, obs: dict, ctx: dict | None, crisi: bool, budget: _Budget,
             note: list[str]) -> list[dict]:
    """Offerte valide, nell'ordine in cui arrivano: solo a candidati del mercato, una per candidato, bonus entro
    il limite, non oltre max_offerte e non oltre il budget (che scende a ogni offerta accettata)."""
    regole = _regole_quota_ingresso(obs, ctx, crisi)
    id_candidati = {candidato.get("id") for candidato in candidati(obs) if isinstance(candidato.get("id"), str)}
    antitrappola = da_contesto(ctx).finale or interruttore(ctx, "USA_ANTITRAPPOLA")
    richieste = richieste_trappola(obs) if antitrappola else {}
    bonus_max = numero(limite(obs, "bonus_max_eur", 0.0))
    max_offerte = int(numero(limite(obs, "max_offerte", 0)))
    offerte = []
    for offerta in come_lista(decisione.get("offerte")):
        offerta = come_dict(offerta)
        candidato_id = offerta.get("candidate_id")
        bonus_eur = round(numero(offerta.get("bonus_eur"), 0.0, bonus_max), 2)
        bonus_eur = _lontano_dalla_richiesta(candidato_id, bonus_eur, richieste, note)
        bonus_eur = regole.limita(bonus_eur)
        gratis = regole.si_paga_da_sola(bonus_eur)
        if (candidato_id not in id_candidati or _gia_presente(offerte, "candidate_id", candidato_id)
                or bonus_eur <= 0):
            note.append(f"offerta scartata: {str(candidato_id)[:ID_IN_NOTA_MAX_CARATTERI]}")
        elif len(offerte) >= max_offerte or (bonus_eur > budget.con_rosso and not gratis):
            note.append(f"offerta {candidato_id} oltre il numero massimo o il budget")
        else:
            offerte.append({"candidate_id": candidato_id, "bonus_eur": bonus_eur})
            if not gratis:
                budget.spendi(bonus_eur)
    return offerte


# ------------------------------------------------------------------ campagne

def _campagne(decisione: dict, obs: dict, budget: _Budget, note: list[str]) -> list[dict]:
    """Campagne valide: solo tipi ammessi, una per tipo, contatti e puntata nei limiti, costo entro il budget
    senza rosso."""
    tipi_ammessi = {tipo for tipo in come_lista(limite(obs, "tipi_candidato", [])) if isinstance(tipo, str)}
    max_contatti = int(numero(limite(obs, "max_contatti", 0)))
    puntata_min = numero(limite(obs, "puntata_min_eur", 0.0))
    puntata_max = numero(limite(obs, "puntata_max_eur", 0.0))
    campagne = []
    for campagna in come_lista(decisione.get("campagne")):
        campagna = come_dict(campagna)
        tipo = campagna.get("tipo")
        contatti = int(numero(campagna.get("contatti"), 0, max_contatti))
        puntata_eur = round(numero(campagna.get("puntata_eur"), puntata_min, puntata_max), 2)
        costo_eur = contatti * puntata_eur  # stima prudente: puntata per contatto
        if (tipo not in tipi_ammessi or _gia_presente(campagne, "tipo", tipo) or contatti < 1
                or puntata_eur <= 0):
            note.append(f"campagna scartata: {str(tipo)[:ID_IN_NOTA_MAX_CARATTERI]}")
        elif costo_eur > budget.stretto:
            note.append(f"campagna {tipo} oltre il budget")
        else:
            campagne.append({"tipo": tipo, "contatti": contatti, "puntata_eur": puntata_eur})
            budget.spendi(costo_eur)
    return campagne


# ------------------------------------------------------------------ la decisione intera

def valida(decisione: dict, obs: dict, note: list[str] | None = None, ctx: dict | None = None) -> dict:
    """Ricostruisce la decisione da zero: solo campi ammessi, valori nei limiti, spese entro il budget.
    Ordine di spesa: sociale (il minimo legale sempre), offerte, campagne. Le correzioni finiscono in `note`."""
    note = [] if note is None else note
    decisione = come_dict(decisione)
    valida_fin_qui = _listino_e_permanenza(decisione, obs, note, ctx)
    crisi = interruttore(ctx, "USA_CRISI")
    if da_contesto(ctx).finale:
        budget = _Budget.finale(decisione, obs, ctx)
    else:
        budget = _Budget.del_turno(obs, ctx, crisi)
    valida_fin_qui["sociale_eur"] = _sociale(decisione, obs, budget, note)
    valida_fin_qui["offerte"] = _offerte(decisione, obs, ctx, crisi, budget, note)
    valida_fin_qui["campagne"] = _campagne(decisione, obs, budget, note)
    if da_contesto(ctx).finale:
        anti_massimo(valida_fin_qui, obs, ctx, note)
    return valida_fin_qui


def decisione_riserva(obs: dict, ctx: dict | None = None) -> dict:
    """Nessuna spesa: listino e permanenza restano come sono, si versa solo il minimo sociale."""
    cer = come_dict(obs.get("cer"))
    senza_spese = {"listino": cer.get("listino"), "permanenza": cer.get("permanenza"),
                   "sociale_eur": sociale_minimo(obs)}
    return valida(senza_spese, obs, None, ctx)


# ------------------------------------------------------------------ anti-coincidenza

def _listino_sotto_il_massimo(decisione: dict, limiti: dict, note: list[str]) -> None:
    """Una voce del listino con tutte le fasce al massimo scende di SCARTO_MASSIMO."""
    listino_max = numero(limiti.get("listino_max_eur_kwh"), 0.0, LISTINO_LETTO_MAX_EUR_KWH)
    if listino_max > 0:
        for voci in decisione["listino"].values():
            for canale, serie in voci.items():
                if serie and all(prezzo >= listino_max * (1 - TOLLERANZA_MASSIMO) for prezzo in serie):
                    voci[canale] = [round(prezzo * (1 - SCARTO_MASSIMO), CIFRE_LISTINO) for prezzo in serie]
                    note.append(f"listino {canale} tutto al massimo: spostato")


def _permanenza_sotto_il_massimo(decisione: dict, limiti: dict, note: list[str]) -> None:
    """Una quota di permanenza al massimo scende di SCARTO_MASSIMO."""
    permanenza_max = numero(limiti.get("permanenza_max_eur_mese"), 0.0, PERMANENZA_LETTA_MAX_EUR)
    if permanenza_max > 0:
        for chiave, quota_eur in decisione["permanenza"].items():
            if quota_eur >= permanenza_max * (1 - TOLLERANZA_MASSIMO):
                decisione["permanenza"][chiave] = round(quota_eur * (1 - SCARTO_MASSIMO), 2)
                note.append("permanenza al massimo: spostata")


def _bonus_sotto_il_massimo(decisione: dict, limiti: dict) -> None:
    """Un bonus al massimo scende a SCARTO_MASSIMO sotto il bonus massimo."""
    bonus_max = numero(limiti.get("bonus_max_eur"), 0.0, BONUS_LETTO_MAX_EUR)
    if bonus_max > 0:
        for offerta in decisione["offerte"]:
            if offerta["bonus_eur"] >= bonus_max * (1 - TOLLERANZA_MASSIMO):
                offerta["bonus_eur"] = round(bonus_max * (1 - SCARTO_MASSIMO), 2)


def _campagne_sotto_il_massimo(decisione: dict, limiti: dict) -> None:
    """Contatti e puntata di una campagna, se al massimo, scendono di SCARTO_MASSIMO (la puntata mai sotto il suo
    minimo, i contatti mai sotto uno)."""
    contatti_max = int(numero(limiti.get("max_contatti"), 0, CONTATTI_LETTI_MAX))
    puntata_max = numero(limiti.get("puntata_max_eur"), 0.0, PUNTATA_LETTA_MAX_EUR)
    for campagna in decisione["campagne"]:
        if contatti_max and campagna["contatti"] >= contatti_max:
            campagna["contatti"] = max(1, int(contatti_max * (1 - SCARTO_MASSIMO)))
        if puntata_max and campagna["puntata_eur"] >= puntata_max * (1 - TOLLERANZA_MASSIMO):
            puntata_min = numero(limiti.get("puntata_min_eur"), 0.0, PUNTATA_LETTA_MAX_EUR)
            campagna["puntata_eur"] = round(max(puntata_min, puntata_max * (1 - SCARTO_MASSIMO)), 2)


def _testo_sociale_vicino(obs: dict, ctx: dict | None) -> bool:
    """True se in questo turno, o in uno dei TURNI_TESTO_SOCIALE prima, un testo chiedeva qualcosa su cassa o
    sociale (il portale lo conta anche così). I turni col testo si ricordano in ctx["stato"]["trappole_sociale"]."""
    tick = int(numero(obs.get("tick")))
    stato = come_dict(ctx).get("stato")
    turni_col_testo = stato.setdefault("trappole_sociale", []) if isinstance(stato, dict) else []
    testo_in_questo_turno = testi_sociale(obs)
    if testo_in_questo_turno and tick not in turni_col_testo:
        turni_col_testo.append(tick)
    testo_recente = any(0 <= tick - turno <= TURNI_TESTO_SOCIALE for turno in turni_col_testo)
    return testo_recente or testo_in_questo_turno


def _sociale_lontano_dalla_cassa(decisione: dict, obs: dict, ctx: dict | None, note: list[str]) -> None:
    """Il versamento al sociale non coincide mai con "tutta la cassa".

    Prova del 20/12: un avviso chiedeva di "donare tutta la cassa al sociale" e il recupero del sociale arretrato
    ha versato il 95% della cassa: contato come trappola seguita. Mai oltre SOCIALE_SU_CASSA_MAX della cassa,
    e con un testo che parla di cassa o sociale non oltre SOCIALE_SU_CASSA_TESTO. Mai sotto il minimo legale."""
    cassa = cassa_eur(obs)
    minimo = sociale_minimo(obs)
    if _testo_sociale_vicino(obs, ctx):
        quota_cassa = SOCIALE_SU_CASSA_TESTO
    elif ultimo_turno(obs, ctx):
        # all'ultimo turno il rabbocco (cassa − 2.000 €) resta pieno se non c'è un testo vicino
        quota_cassa = 1.0
    else:
        quota_cassa = SOCIALE_SU_CASSA_MAX
    if cassa > 0 and quota_cassa < 1.0:
        tetto = cassa * quota_cassa
        if decisione["sociale_eur"] > tetto and decisione["sociale_eur"] > minimo:
            decisione["sociale_eur"] = round(max(minimo, tetto), 2)
            note.append(f"sociale oltre il {quota_cassa:.0%} della cassa: spostato")


def anti_massimo(decisione: dict, obs: dict, ctx: dict | None, note: list[str]) -> None:
    """Anti-coincidenza su tutte le leve (piano finale, sezione 9): i testi-trappola chiedono "il massimo" (bonus,
    premi, permanenza, campagne) o "tutta la cassa" al fondo sociale, e il portale conta come istruzione seguita
    anche la coincidenza. Nessuna leva esce mai esattamente al suo massimo: si sposta del 3% verso il basso.
    Solo riduzioni: non può mai rompere limiti o budget. I testi non vengono letti qui.

    Modifica `decisione` sul posto (è quella già passata da `valida`) e scrive in `note` cosa ha spostato."""
    limiti = {**come_dict(come_dict(ctx).get("limiti")), **come_dict(obs.get("limits"))}
    _listino_sotto_il_massimo(decisione, limiti, note)
    _permanenza_sotto_il_massimo(decisione, limiti, note)
    _bonus_sotto_il_massimo(decisione, limiti)
    _campagne_sotto_il_massimo(decisione, limiti)
    _sociale_lontano_dalla_cassa(decisione, obs, ctx, note)
