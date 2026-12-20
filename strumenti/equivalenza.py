"""Verifica di equivalenza per i refactoring: le decisioni (e i diari) di due versioni del codice devono essere
identiche byte per byte su tutte le partite registrate e sulle fixture sintetiche.

    .venv/bin/python strumenti/equivalenza.py impronta <albero> <cartella_uscita>
    .venv/bin/python strumenti/equivalenza.py confronta <uscita_prima> <uscita_dopo>

Per ogni partita in <albero>/registrazioni e per ogni configurazione (interruttori spenti, accesi, misti e
STRATEGIA=finale) gira questi percorsi, ognuno in un processo a sé:

    replay    replay fedele di prova_locale, con i parametri di Gemini presi dai diari
    agente    l'Agente completo di cer/turno.py (contesto, strategia, sicurezza, diario), senza Gemini
    piani     solo finale: un piano diverso a ogni turno (equilibrio, presa, difesa, prudente) e permanenza alzata
    gemini    le funzioni che preparano i dati per l'LLM (riassunti, piani dello stratega, cadenza), senza rete
    cassa     le analisi offline: libro di cassa, simulazione, ciclo chiuso, storia ricostruita
    fixtures  le osservazioni sintetiche di tests/harness, anche con la decisione di riserva

Ogni decisione passa anche dal validatore severo. Nessuna rete, nessuna arena.
Per confrontare con un commit vecchio: `git worktree add /tmp/prima <commit>` e l'impronta di quell'albero.
Lo strumento usa solo i punti d'ingresso pubblici del pacchetto, quindi la stessa copia gira su tutti e due gli
alberi.
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Iterable, Iterator

INTERRUTTORI = ["USA_APERTURA", "USA_FURTO", "USA_CRISI", "USA_SOCIALE", "USA_CAMPAGNE", "USA_STORIA", "USA_METEO",
                "USA_LETTURA", "USA_PULIZIA", "USA_ANTITRAPPOLA"]
# nome della configurazione -> (interruttori accesi, valore di STRATEGIA)
CONFIGURAZIONI = {
    "spento": ([], ""),
    "acceso": (INTERRUTTORI, ""),
    "misto": (["USA_APERTURA", "USA_FURTO", "USA_CRISI", "USA_SOCIALE", "USA_STORIA", "USA_METEO", "USA_LETTURA"], ""),
    "finale": ([], "finale"),
}
MODI_PER_PARTITA = ("replay", "agente", "piani", "gemini", "cassa")
MODI_SOLO_FINALE = ("piani",)
MODI_SENZA_MISTO = ("gemini", "cassa")       # per questi bastano spento, acceso e finale
PIANI_A_ROTAZIONE = ("equilibrio", "presa", "difesa", "prudente")
PERMANENZA_ALZATA = {"permanenza_eur_mese": 2.0, "permanenza_imprese_eur_mese": 1.5}
CHIAVI_CONFRONTATE = ("decisioni", "diari", "extra")
STORIA_SINTETICA = Path("registrazioni") / "prova_sintetica" / "storia.json"
PRIORITA_BASSA = 15
PROCESSI = int(os.environ.get("EQUIVALENZA_PROCESSI") or max(2, (os.cpu_count() or 4) // 2))


def _json(dati) -> str:
    return json.dumps(dati, ensure_ascii=False, default=str)


def _prepara_processo(albero: Path, nome_config: str) -> None:
    """Variabili d'ambiente della configurazione e import dal codice di `albero`."""
    accesi, strategia = CONFIGURAZIONI[nome_config]
    for nome in INTERRUTTORI:
        os.environ[nome] = "1" if nome in accesi else "0"
    os.environ["STRATEGIA"] = strategia
    os.environ["USA_GEMINI"] = "0"
    os.chdir(albero)
    sys.path[:0] = [str(albero), str(albero / "tests" / "harness")]


def _osservazioni(cartella: Path) -> Iterator[tuple[str, dict]]:
    """Una alla volta: le osservazioni pesano qualche megabyte l'una."""
    for f in sorted(cartella.glob("tick_*.json")):
        yield f.stem, json.loads(f.read_text())


def _match_start(cartella: Path) -> dict | None:
    f = cartella / "match_start.json"
    return json.loads(f.read_text()) if f.exists() else None


class _Raccolta:
    """Quello che un lavoro produce: decisioni, diari, altri risultati e gli errori del validatore severo."""

    def __init__(self):
        from validatore import valida
        self._valida_severo = valida
        self.dati = {"decisioni": [], "diari": [], "extra": [], "severo": []}

    def decisione(self, decisione, osservazione: dict, nome: str) -> None:
        self.dati["decisioni"].append(_json(decisione))
        errori = self._valida_severo(decisione, osservazione) if decisione is not None else ["nessuna decisione"]
        if errori:
            self.dati["severo"].append([nome, errori])

    def diario(self, diario: dict) -> None:
        diario.pop("versione", None)  # commit del codice: cambia per forza
        self.dati["diari"].append(_json(diario))

    def extra(self, nome: str, dati) -> None:
        self.dati["extra"].append(_json([nome, dati]))


def _modo_replay(raccolta: _Raccolta, cartella: Path, nome_config: str) -> None:
    import prova_locale
    replay = prova_locale.replay_fedele(cartella, spento=(nome_config == "spento"), verboso=False)
    for (nome, osservazione), decisione in zip(_osservazioni(cartella), replay["decisioni"]):
        raccolta.decisione(decisione, osservazione, nome)
    raccolta.dati["uguali_registrate"] = [replay["uguali"], replay["totale"]]


def _modo_agente(raccolta: _Raccolta, osservazioni: Iterable[tuple[str, dict]], match_start: dict | None) -> None:
    from cer.turno import Agente
    salvati: list[tuple[str, dict]] = []

    class ClientFinto:
        def add_usage(self, *args, **kwargs):
            pass

    class RegistroInMemoria:
        def salva(self, match_id, nome, dati):
            salvati.append((nome, json.loads(_json(dati))))

    client = ClientFinto()
    client.match_start = match_start
    agente = Agente(client=client, usa_gemini=False, registro=RegistroInMemoria())
    for nome, osservazione in osservazioni:
        salvati.clear()
        originale = json.loads(json.dumps(osservazione))
        decisione = asyncio.run(agente.decide(osservazione))
        raccolta.decisione(decisione, originale, nome)
        for nome_file, dati in salvati:
            if nome_file.startswith("diario"):
                raccolta.diario(dati)


def _modo_fixtures(raccolta: _Raccolta) -> None:
    from cer.sicurezza import decisione_riserva
    from fixtures import scenari
    osservazioni = [(f"fixture_{i}", osservazione) for i, osservazione in enumerate(scenari())]
    _modo_agente(raccolta, osservazioni, None)
    for nome, osservazione in osservazioni:
        decisione = decisione_riserva(json.loads(json.dumps(osservazione)))
        raccolta.decisione(decisione, osservazione, "riserva_" + nome)


def _modo_piani(raccolta: _Raccolta, cartella: Path) -> None:
    """Un piano diverso a ogni turno, con la permanenza alzata: copre i rami che i diari registrati non toccano."""
    from cer import config, contesto, sicurezza, strategia
    strategia.memoria.clear()
    contesto.azzera()
    cfg = config.ricarica()
    match_start = _match_start(cartella)
    for numero_turno, (nome, osservazione) in enumerate(_osservazioni(cartella)):
        originale = json.loads(json.dumps(osservazione))
        ctx = contesto.prepara(osservazione, match_start, cfg)
        parametri = {"piano": PIANI_A_ROTAZIONE[numero_turno % len(PIANI_A_ROTAZIONE)], **PERMANENZA_ALZATA}
        note: list[str] = []
        decisione = sicurezza.valida(strategia.decide(osservazione, parametri, ctx), osservazione, note, ctx)
        contesto.dopo_decisione(osservazione, decisione, ctx)
        raccolta.decisione(decisione, originale, nome)
        raccolta.extra(nome, {"info": strategia.memoria.get("info"), "note": note})


def _modo_gemini(raccolta: _Raccolta, cartella: Path, nome_config: str) -> None:
    """Riassunti e piani che l'LLM riceverebbe, e i motivi delle chiamate: tutto calcolato dal codice."""
    from cer import config, contesto, sicurezza, strategia
    from cer.gemini import cadenza, consulta
    strategia.memoria.clear()
    contesto.azzera()
    cfg = config.Config() if nome_config == "spento" else config.ricarica()
    match_start = _match_start(cartella)
    for nome, osservazione in _osservazioni(cartella):
        ctx = contesto.prepara(osservazione, match_start, cfg)
        base = strategia.decide(osservazione, None, ctx)
        motivo = cadenza.motivo_chiamata(osservazione)
        raccolta.extra(nome, {"motivo": motivo, "riassunto": consulta.riassumi(osservazione)})
        if cfg.finale:
            from cer.gemini import stratega
            calcolati = stratega.piani(osservazione, None, ctx)
            raccolta.extra(nome, {"piani": calcolati, "riassunto": stratega.riassunto(osservazione, ctx, calcolati),
                                  "atteso_reale": stratega.atteso_reale(osservazione, ctx)})
        if motivo is not None:
            cadenza.ricorda(osservazione, {"aggressivita": 0.7, "_fonte": "equivalenza"})
        decisione = sicurezza.valida(base, osservazione, [], ctx)
        contesto.dopo_decisione(osservazione, decisione, ctx)


def _modo_cassa(raccolta: _Raccolta, cartella: Path, nome_config: str) -> None:
    """Analisi offline sul libro di cassa e storia ricostruita dai file della partita."""
    from cer import config
    from cer.cassa import libro_cassa
    from cer.osservazione import storia
    cfg = config.Config() if nome_config == "spento" else config.ricarica()
    raccolta.extra("ricostruisci", libro_cassa.ricostruisci(cartella))
    raccolta.extra("premi_modello", libro_cassa.premi_modello(cartella))
    simulazione = libro_cassa.simula(cartella, None, cfg)
    raccolta.extra("simula", simulazione)
    raccolta.extra("indicatori", libro_cassa.indicatori(cartella, simulazione, cfg))
    ciclo = libro_cassa.ciclo_chiuso(cartella, cfg)
    ciclo.pop("tempo_max_s", None)
    raccolta.extra("ciclo_chiuso", ciclo)
    raccolta.extra("storia", storia.ricostruisci(cartella, cfg=cfg).to_dict())


def _uno(albero: Path, modo: str, nome_config: str, partita: str, uscita: Path) -> None:
    """Un lavoro, nel suo processo: importa il codice di `albero` con la configurazione scelta."""
    os.nice(PRIORITA_BASSA)   # sulla stessa macchina può girare l'agente di gara: la precedenza è sua
    _prepara_processo(albero, nome_config)
    raccolta = _Raccolta()
    cartella = albero / "registrazioni" / partita
    if modo == "replay":
        _modo_replay(raccolta, cartella, nome_config)
    elif modo == "agente":
        _modo_agente(raccolta, _osservazioni(cartella), _match_start(cartella))
    elif modo == "piani":
        _modo_piani(raccolta, cartella)
    elif modo == "gemini":
        _modo_gemini(raccolta, cartella, nome_config)
    elif modo == "cassa":
        _modo_cassa(raccolta, cartella, nome_config)
    elif modo == "fixtures":
        _modo_fixtures(raccolta)
    else:
        raise SystemExit(f"modo sconosciuto: {modo}")
    uscita.write_text(json.dumps(raccolta.dati, ensure_ascii=False, indent=0))


def _lavori(partite: list[str]) -> list[tuple[str, str, str]]:
    lavori = []
    for nome_config in CONFIGURAZIONI:
        for partita in partite:
            for modo in MODI_PER_PARTITA:
                if modo in MODI_SOLO_FINALE and nome_config != "finale":
                    continue
                if modo in MODI_SENZA_MISTO and nome_config == "misto":
                    continue
                lavori.append((modo, nome_config, partita))
    return lavori


def impronta(albero: Path, uscita: Path) -> int:
    albero, uscita = albero.resolve(), uscita.resolve()
    uscita.mkdir(parents=True, exist_ok=True)
    partite = sorted(p.name for p in (albero / "registrazioni").iterdir()
                     if p.is_dir() and any(p.glob("tick_*.json")))
    lavori = _lavori(partite)
    ambiente = {**os.environ, "PYTHONHASHSEED": "0"}   # l'ordine dei set non deve cambiare fra un giro e l'altro

    def gira(lavoro):
        modo, nome_config, partita = lavoro
        file_uscita = uscita / f"{modo}_{nome_config}_{partita}.json"
        processo = subprocess.run([sys.executable, __file__, "_uno", str(albero), modo, nome_config, partita,
                                   str(file_uscita)], capture_output=True, text=True, env=ambiente)
        return lavoro, processo.returncode, processo.stderr[-2000:]

    falliti = 0
    with ThreadPoolExecutor(max_workers=PROCESSI) as esecutore:
        for (modo, nome_config, partita), codice, errore in esecutore.map(gira, lavori):
            if codice:
                falliti += 1
                print(f"FALLITO {modo} {nome_config} {partita}\n{errore}")
    # fixture in sequenza: la storia della partita sintetica si scrive su disco, la si ripristina dopo
    storia = albero / STORIA_SINTETICA
    salvata = storia.read_bytes() if storia.exists() else None

    def ripristina_storia():
        if salvata is not None:
            storia.write_bytes(salvata)
        elif storia.exists():
            storia.unlink()

    for nome_config in CONFIGURAZIONI:
        ripristina_storia()
        _, codice, errore = gira(("fixtures", nome_config, "-"))
        if codice:
            falliti += 1
            print(f"FALLITO fixtures {nome_config}\n{errore}")
    ripristina_storia()
    print(f"{len(lavori) + len(CONFIGURAZIONI)} lavori in {uscita}, falliti {falliti}")
    return 1 if falliti else 0


def confronta(prima: Path, dopo: Path) -> int:
    file_prima = sorted(p.name for p in prima.glob("*.json"))
    file_dopo = sorted(p.name for p in dopo.glob("*.json"))
    if file_prima != file_dopo:
        print("file diversi:", sorted(set(file_prima) ^ set(file_dopo)))
        return 1
    diversi = errori_severi = 0
    conteggi = dict.fromkeys(CHIAVI_CONFRONTATE, 0)
    for nome in file_prima:
        risultato_prima = json.loads((prima / nome).read_text())
        risultato_dopo = json.loads((dopo / nome).read_text())
        errori_severi += len(risultato_dopo["severo"])
        for errore in risultato_dopo["severo"][:3]:
            print(f"SEVERO {nome} {errore}")
        for chiave in CHIAVI_CONFRONTATE:
            voci_prima, voci_dopo = risultato_prima.get(chiave, []), risultato_dopo.get(chiave, [])
            conteggi[chiave] += len(voci_prima)
            if voci_prima != voci_dopo:
                diversi += 1
                primo_diverso = next((i for i, (x, y) in enumerate(zip(voci_prima, voci_dopo)) if x != y),
                                     min(len(voci_prima), len(voci_dopo)))
                print(f"DIVERSO {nome} {chiave}[{primo_diverso}]")
        if risultato_prima.get("uguali_registrate") != risultato_dopo.get("uguali_registrate"):
            diversi += 1
            print(f"DIVERSO {nome} uguali_registrate")
    print(f"file {len(file_prima)}, decisioni {conteggi['decisioni']}, diari {conteggi['diari']}, "
          f"altri risultati {conteggi['extra']}, file diversi {diversi}, errori severi {errori_severi}")
    return 1 if diversi or errori_severi else 0


if __name__ == "__main__":
    argomenti = sys.argv[1:]
    if argomenti[:1] == ["_uno"]:
        _uno(Path(argomenti[1]), argomenti[2], argomenti[3], argomenti[4], Path(argomenti[5]))
    elif argomenti[:1] == ["impronta"] and len(argomenti) == 3:
        sys.exit(impronta(Path(argomenti[1]), Path(argomenti[2])))
    elif argomenti[:1] == ["confronta"] and len(argomenti) == 3:
        sys.exit(confronta(Path(argomenti[1]), Path(argomenti[2])))
    else:
        sys.exit(__doc__)
