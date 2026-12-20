"""Rigioca la strategia sulle osservazioni salvate, senza arena e senza Gemini (salvo --gemini).

    .venv/bin/python prova_locale.py                       # ultima manche registrata
    .venv/bin/python prova_locale.py registrazioni/<id>   # una manche precisa
    .venv/bin/python prova_locale.py --finto-gemini        # parametri casuali al posto di Gemini (prova del flusso)
    .venv/bin/python prova_locale.py --gemini              # anche con Gemini vero (servono le credenziali)
    .venv/bin/python prova_locale.py --fedele registrazioni/<id>   # replay fedele: ricalcola ogni decisione
                                                           # con i parametri Gemini del diario e la confronta
                                                           # con decisione_XXX.json (interruttori da .env/os.environ)
    .venv/bin/python prova_locale.py --fedele --spento <cartella>  # come sopra, con tutti gli interruttori spenti

Nota: le osservazioni registrate contengono il listino giocato allora; qui viene sostituito con quello
deciso dalla nostra strategia al turno prima, così l'ammorbidimento del listino si comporta come in gara.
"""
from __future__ import annotations

import asyncio
import json
import random
import sys
import time
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).parent / ".env")

from cer import comuni, config, contesto, sicurezza, strategia  # noqa: E402

TOLLERANZA_NUMERI = 1e-6        # due numeri di una decisione sono uguali entro questa differenza
TEMPO_GEMINI_S = 30             # secondi concessi a Gemini con --gemini
DIFFERENZE_STAMPATE = 4         # differenze mostrate per turno dal replay fedele
QUOTA_SOCIALE_CASUALE_MAX = 0.2  # con --finto-gemini la quota sociale è tirata a caso fra 0 e questo valore
CASSA_MINIMA_LETTA_CENT = -1e12  # la cassa (centesimi) può essere negativa: si legge fino a questo limite


def cartella_da_usare(args: list[str]) -> Path:
    """La cartella della manche: il primo argomento, oppure l'ultima registrazione modificata."""
    if args:
        return Path(args[0])
    registrazioni = Path(__file__).parent / "registrazioni"
    manche = [cartella for cartella in registrazioni.glob("*") if cartella.is_dir()]
    if not manche:
        sys.exit("nessuna registrazione: fai prima girare agente.py in una partita")
    return max(manche, key=lambda cartella: cartella.stat().st_mtime)


def _premi_in_riga(premi: list[float]) -> str:
    """I premi di una voce del listino su una riga, con tre decimali."""
    return "[" + " ".join(f"{premio:.3f}" for premio in premi) + "]"


def _confronta(registrata, rigiocata, percorso="") -> list[str]:
    """Differenze fra due decisioni (al centesimo di centesimo sui numeri).
    Ogni differenza è una riga `percorso: valore registrato != valore rigiocato`."""
    if isinstance(registrata, dict) and isinstance(rigiocata, dict):
        differenze = []
        for chiave in sorted(set(registrata) | set(rigiocata)):
            differenze += _confronta(registrata.get(chiave), rigiocata.get(chiave), f"{percorso}.{chiave}")
        return differenze
    if isinstance(registrata, list) and isinstance(rigiocata, list):
        if len(registrata) != len(rigiocata):
            return [f"{percorso}: lunghezza {len(registrata)} != {len(rigiocata)}"]
        differenze = []
        for indice, (elemento_registrato, elemento_rigiocato) in enumerate(zip(registrata, rigiocata)):
            differenze += _confronta(elemento_registrato, elemento_rigiocato, f"{percorso}[{indice}]")
        return differenze
    sono_numeri = (isinstance(registrata, (int, float)) and isinstance(rigiocata, (int, float))
                   and not isinstance(registrata, bool))
    if sono_numeri:
        if abs(registrata - rigiocata) <= TOLLERANZA_NUMERI:
            return []
        return [f"{percorso}: {registrata} != {rigiocata}"]
    return [] if registrata == rigiocata else [f"{percorso}: {registrata!r} != {rigiocata!r}"]


def _leggi_se_esiste(file: Path, se_manca):
    """Il JSON del file, oppure `se_manca` se il file non c'è."""
    return json.loads(file.read_text()) if file.exists() else se_manca


def _gemini_in_gioco(diario: dict) -> bool:
    """True se in quel turno la partita vera è passata da Gemini: risposta nuova o riusata, errore o salto.
    In tutti questi casi l'agente aveva applicato gli ultimi parametri di Gemini che conosceva."""
    return bool(diario.get("gemini") or diario.get("gemini_errore") or diario.get("gemini_saltato"))


def replay_fedele(cartella: Path, spento: bool = False, verboso: bool = True, ctx_fn=None) -> dict:
    """Rigioca la manche come in gara: osservazioni registrate (con il listino giocato allora), parametri Gemini
    presi dal diario (anche nei turni di riuso), sicurezza.valida, poi confronto con decisione_XXX.json.
    Con spento=True ogni interruttore di config è spento: deve tornare 25/25 sulla manche 1.
    ctx_fn(obs, match_start) -> ctx permette di provare il contesto della manche 2 (default: contesto.prepara
    con gli interruttori di config). Ritorna {"uguali", "totale", "differenze", "decisioni", "tempi"}:
    turni identici e turni confrontati, {turno: righe di differenza}, le decisioni rigiocate (tutte, anche
    senza decisione registrata) e i secondi di calcolo di ogni turno."""
    strategia.memoria.clear()
    contesto.azzera()
    cfg = config.Config() if spento else config.ricarica()
    match_start = _leggi_se_esiste(cartella / "match_start.json", None)
    parametri_gemini = None     # gli ultimi letti dai diari: valgono anche nei turni successivi, come in gara
    uguali, totale = 0, 0
    differenze: dict[int, list[str]] = {}
    decisioni: list[dict] = []
    tempi: list[float] = []
    for file_osservazione in sorted(cartella.glob("tick_*.json")):
        tick = file_osservazione.stem.split("_")[1]
        obs = json.loads(file_osservazione.read_text())
        diario = _leggi_se_esiste(cartella / f"diario_{tick}.json", {})
        inizio = time.time()
        ctx = ctx_fn(obs, match_start) if ctx_fn else contesto.prepara(obs, match_start, cfg)
        decisione = strategia.decide(obs, None, ctx)
        if isinstance(diario.get("gemini"), dict):
            parametri_gemini = diario["gemini"]
        if parametri_gemini is not None and _gemini_in_gioco(diario):
            decisione = strategia.applica_proposta(decisione, parametri_gemini)
        decisione = sicurezza.valida(decisione, obs, [], ctx)
        contesto.dopo_decisione(obs, decisione, ctx)
        tempi.append(time.time() - inizio)
        decisioni.append(decisione)

        file_decisione = cartella / f"decisione_{tick}.json"
        if not file_decisione.exists():
            continue
        totale += 1
        differenze_del_turno = _confronta(json.loads(file_decisione.read_text()), decisione)
        if differenze_del_turno:
            differenze[int(tick)] = differenze_del_turno
            if verboso:
                print(f"turno {tick}: DIVERSO ({len(differenze_del_turno)}) "
                      f"{differenze_del_turno[:DIFFERENZE_STAMPATE]}")
        else:
            uguali += 1
    if verboso:
        print(f"{cartella.name}: {uguali}/{totale} decisioni identiche, tempo max {max(tempi or [0]):.2f}s")
    return {"uguali": uguali, "totale": totale, "differenze": differenze, "decisioni": decisioni, "tempi": tempi}


def _proposta_casuale() -> dict:
    """Parametri tirati a caso al posto di Gemini (--finto-gemini): servono solo a provare il flusso."""
    return {"aggressivita": random.random(), "fase": random.choice(strategia.FASI),
            "quota_sociale": random.uniform(0, QUOTA_SOCIALE_CASUALE_MAX), "motivazione": "prova"}


async def _con_proposta(decisione: dict, obs: dict, gemini_vero: bool) -> dict:
    """La decisione con sopra i parametri proposti da Gemini (vero o finto). Se la proposta fallisce resta la
    decisione del codice."""
    try:
        if gemini_vero:
            from cer.gemini.consulta import proponi
            proposta = await proponi(obs, TEMPO_GEMINI_S)
        else:
            proposta = _proposta_casuale()
        print(f"  parametri proposti: {json.dumps(strategia.parametri(proposta))}")
        return strategia.applica_proposta(decisione, proposta)
    except Exception as errore:  # noqa: BLE001
        print(f"  gemini fallito, resta la strategia in codice: {errore!r}")
        return decisione


def _stampa_turno(nome_turno: str, secondi: float, obs: dict, decisione: dict, note: list[str]) -> None:
    """Il riepilogo del turno: cassa e note della strategia, listino deciso, spesa attesa, offerte, sociale e
    le correzioni fatte dalla validazione."""
    info = strategia.memoria.get("info", {})
    cassa_eur = comuni.numero(obs.get("cer", {}).get("cash_cents"), CASSA_MINIMA_LETTA_CENT) / 100
    listino = decisione["listino"]
    print(f"{nome_turno} ({secondi:.2f}s) cassa {cassa_eur:8.0f} €  tariffa {info.get('tariffa')}"
          f"  fase2 {info.get('fase2')}  k_imm {info.get('k_imm')}  a rischio {len(info.get('a_rischio', []))}")
    print(f"   immissione fam {_premi_in_riga(listino['non_impresa']['immissione'])}"
          f"  imprese {_premi_in_riga(listino['impresa']['immissione'])}")
    print(f"   prelievo   fam {_premi_in_riga(listino['non_impresa']['prelievo'])}"
          f"  imprese {_premi_in_riga(listino['impresa']['prelievo'])}")
    note_offerte = info.get("offerte", {})
    offerte = decisione["offerte"]
    bonus_totale_eur = sum(offerta["bonus_eur"] for offerta in offerte)
    print(f"   spesa listino attesa {info.get('costo_listino')} € su entrata attesa {info.get('entrata_attesa')} €"
          f"  | offerte {len(offerte)} ({note_offerte.get('metodo')}), bonus totale {bonus_totale_eur:.0f} €"
          f"  | sociale {decisione['sociale_eur']:.2f}  permanenza {decisione['permanenza']['non_impresa_eur_mese']}")
    for nota in note:
        print(f"   corretto: {nota}")


async def replay_semplice(cartella: Path, gemini: bool, finto: bool) -> None:
    """Rigioca la manche turno per turno e stampa cosa decide la strategia di adesso. Dal secondo turno il
    listino e la permanenza dell'osservazione sono quelli decisi qui al turno prima (vedi la nota in cima)."""
    print(f"manche: {cartella}")
    decisione_precedente = None
    for file_osservazione in sorted(cartella.glob("tick_*.json")):
        obs = json.loads(file_osservazione.read_text())
        if decisione_precedente is not None and isinstance(obs.get("cer"), dict):
            obs["cer"]["listino"] = decisione_precedente["listino"]
            obs["cer"]["permanenza"] = decisione_precedente["permanenza"]
        inizio = time.time()
        decisione = strategia.decide(obs)
        if gemini or finto:
            decisione = await _con_proposta(decisione, obs, gemini_vero=gemini)
        note: list[str] = []
        decisione = sicurezza.valida(decisione, obs, note)
        secondi = time.time() - inizio
        decisione_precedente = decisione
        _stampa_turno(file_osservazione.stem, secondi, obs, decisione, note)


async def main() -> None:
    """Legge la riga di comando: --fedele fa il replay fedele (esce con 0 se ogni decisione è identica, 1 se
    no), altrimenti il replay semplice, con --gemini o --finto-gemini se chiesti."""
    argomenti = [argomento for argomento in sys.argv[1:] if not argomento.startswith("--")]
    if "--fedele" in sys.argv:
        replay = replay_fedele(cartella_da_usare(argomenti), spento="--spento" in sys.argv)
        sys.exit(0 if replay["uguali"] == replay["totale"] else 1)
    gemini, finto = "--gemini" in sys.argv, "--finto-gemini" in sys.argv
    await replay_semplice(cartella_da_usare(argomenti), gemini, finto)


if __name__ == "__main__":
    asyncio.run(main())
