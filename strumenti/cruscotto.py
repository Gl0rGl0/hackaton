"""Cruscotto della partita: legge registrazioni/ e la mostra nel browser.

    .venv/bin/python strumenti/cruscotto.py              # poi apri http://127.0.0.1:8770
    .venv/bin/python strumenti/cruscotto.py <cartella>   # altre registrazioni

Il server risponde a tre indirizzi: `/` (la pagina cruscotto.html), `/api/manche` (elenco delle partite) e
`/api/manche/<id>` (i turni di una partita). Le chiavi dei JSON le legge cruscotto.html: non vanno rinominate.
"""
from __future__ import annotations

import json
import math
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))  # per importare cer dalla cartella strumenti
from cer.comuni import FASCE, come_dict, come_lista, numero  # noqa: E402
from cer.percorsi import REGISTRAZIONI as _REGISTRAZIONI  # noqa: E402
from cer.sociale.minimo import sociale_minimo  # noqa: E402

QUI = Path(__file__).parent
REGISTRAZIONI = Path(sys.argv[1]) if len(sys.argv) > 1 else _REGISTRAZIONI
PORTA = 8770
NOME_OK = re.compile(r"[\w.\-]{1,80}")   # id di partita ammessi nell'indirizzo: senza barre, non si esce dalla cartella
_cache: dict[Path, tuple[float, dict]] = {}  # per file: data di modifica e contenuto già letto

ORE_DEL_GIORNO = 24
KWH_ORARI_MAX = 1e5             # una riga oraria con più kWh di così è un dato sporco e viene scartata
KWP_MAX_PER_MEMBRO = 1000       # kWp: un valore più alto viene riportato a questo
FIDO_SE_MANCA_EUR = 7500        # fido mostrato se l'osservazione non lo dice
MOTIVI_USCITA_MAX = 10          # motivi d'uscita mostrati per turno
CANALI = ("immissione", "prelievo")


def leggi(file: Path):
    """Il JSON del file, None se non c'è o non è leggibile. Un file non modificato si rilegge dalla cache:
    il browser richiede la partita a ogni aggiornamento."""
    try:
        modificato = file.stat().st_mtime
    except OSError:
        return None
    if file in _cache and _cache[file][0] == modificato:
        return _cache[file][1]
    try:
        dati = json.loads(file.read_text())
    except (OSError, ValueError):
        return None
    _cache[file] = (modificato, dati)
    return dati


def _ora_iso(testo: str) -> int:
    """L'ora (0-23) di un timestamp ISO; solleva ValueError se non lo è."""
    return datetime.fromisoformat(testo.replace("Z", "+00:00")).hour


def ora_del_giorno(inizio, ora) -> int | None:
    """`ora` può essere un indice dall'inizio del turno o un timestamp ISO.
    Ritorna l'ora del giorno (0-23), None se non si riesce a leggerla."""
    if isinstance(ora, str):
        try:
            return _ora_iso(ora)
        except ValueError:
            return None
    ore_dall_inizio = numero(ora, default=-1)
    if ore_dall_inizio < 0:
        return None
    ora_di_inizio = 0
    if isinstance(inizio, str):
        try:
            ora_di_inizio = _ora_iso(inizio)
        except ValueError:
            pass
    return (ora_di_inizio + int(ore_dall_inizio)) % ORE_DEL_GIORNO


def _riga_valida(riga, ore_gia_viste: set) -> tuple[float, float] | None:
    """(immessa, prelevata) in kWh di una riga `[ora, immessa, prelevata]` della serie di un membro; None se la
    riga è malformata, ripete un'ora già vista o ha valori negativi o assurdi."""
    if not isinstance(riga, list) or len(riga) < 3 or isinstance(riga[0], (list, dict)) or riga[0] in ore_gia_viste:
        return None
    immessa_kwh, prelevata_kwh = numero(riga[1], default=-1), numero(riga[2], default=-1)
    if immessa_kwh < 0 or prelevata_kwh < 0 or immessa_kwh > KWH_ORARI_MAX or prelevata_kwh > KWH_ORARI_MAX:
        return None
    return immessa_kwh, prelevata_kwh


def _profilo_medio(somma_per_ora: list[float], ore_contate: list[int]) -> list[float | None]:
    """kWh medi per ogni ora del giorno; None per le ore senza dati."""
    return [round(somma_per_ora[ora] / ore_contate[ora], 2) if ore_contate[ora] else None
            for ora in range(ORE_DEL_GIORNO)]


def energia(membri: list[dict]) -> dict:
    """Energia condivisa del turno precedente, ricalcolata ora per ora dalle serie dei membri.

    Ritorna i kWh immessi, prelevati e condivisi (per ogni ora il minimo fra immessa e prelevata di tutta la
    CER), il profilo medio per ora del giorno e quante righe delle serie sono state scartate."""
    immessa_per_ora, prelevata_per_ora = defaultdict(float), defaultdict(float)   # chiave: l'ora come sta nella serie
    ora_del_giorno_per_ora: dict = {}
    righe_scartate = 0
    for membro in membri:
        serie = come_dict(membro.get("last_tick_kwh"))
        ore_gia_viste = set()
        for riga in come_lista(serie.get("serie")):
            valori = _riga_valida(riga, ore_gia_viste)
            if valori is None:
                righe_scartate += 1
                continue
            immessa_kwh, prelevata_kwh = valori
            ora = riga[0]
            ore_gia_viste.add(ora)
            immessa_per_ora[ora] += immessa_kwh
            prelevata_per_ora[ora] += prelevata_kwh
            ora_del_giorno_per_ora.setdefault(ora, ora_del_giorno(serie.get("inizio"), ora))

    somma_immessa, somma_prelevata = [0.0] * ORE_DEL_GIORNO, [0.0] * ORE_DEL_GIORNO
    ore_contate = [0] * ORE_DEL_GIORNO
    for ora, ora_giorno in ora_del_giorno_per_ora.items():
        if ora_giorno is not None:
            somma_immessa[ora_giorno] += immessa_per_ora[ora]
            somma_prelevata[ora_giorno] += prelevata_per_ora[ora]
            ore_contate[ora_giorno] += 1
    return {
        "immessa_kwh": round(sum(immessa_per_ora.values()), 1),
        "prelevata_kwh": round(sum(prelevata_per_ora.values()), 1),
        "condivisa_kwh": round(sum(min(immessa_per_ora[ora], prelevata_per_ora[ora]) for ora in immessa_per_ora), 1),
        "profilo_immessa": _profilo_medio(somma_immessa, ore_contate),
        "profilo_prelevata": _profilo_medio(somma_prelevata, ore_contate),
        "righe_scartate": righe_scartate,
    }


def listino_di(listino) -> dict:
    """I premi per fascia dei non-impresa (quelli mostrati nel grafico), per immissione e prelievo."""
    non_impresa = come_dict(come_dict(listino).get("non_impresa"))
    return {canale: [numero(premio) for premio in come_lista(non_impresa.get(canale))[:FASCE]] for canale in CANALI}


def media_altri(cers: list) -> dict:
    """Il listino medio delle altre CER, fascia per fascia; None per un canale se nessuna ha le sei fasce."""
    medie = {}
    for canale in CANALI:
        listini = [listino_di(come_dict(concorrente).get("listino"))[canale] for concorrente in cers]
        completi = [premi for premi in listini if len(premi) == FASCE]
        if completi:
            medie[canale] = [round(sum(premi[fascia] for premi in completi) / len(completi), 4)
                             for fascia in range(FASCE)]
        else:
            medie[canale] = None
    return medie


def testo(valore, massimo_caratteri=200) -> str:
    """Il valore come testo corto da mostrare: una stringa tagliata, o il JSON tagliato di tutto il resto."""
    if isinstance(valore, str):
        return valore[:massimo_caratteri]
    return json.dumps(valore, ensure_ascii=False)[:massimo_caratteri]


def _solo_numeri(valori: dict) -> dict:
    """Le voci con un numero finito (niente bool, testi, NaN)."""
    return {chiave: valore for chiave, valore in valori.items()
            if isinstance(valore, (int, float)) and not isinstance(valore, bool) and math.isfinite(valore)}


def _spesa_campagne_eur(campagne: list) -> float:
    """Contatti per puntata, sommati su tutte le campagne della decisione."""
    return sum(numero(come_dict(campagna).get("contatti")) * numero(come_dict(campagna).get("puntata_eur"))
               for campagna in campagne)


def turno(cartella: Path, file_osservazione: Path) -> dict | None:
    """La riga del cruscotto per un turno: osservazione, decisione e diario messi insieme.
    None se l'osservazione non è leggibile."""
    obs = leggi(file_osservazione)
    if not isinstance(obs, dict):
        return None
    numero_turno = file_osservazione.stem.split("_")[1]
    decisione = come_dict(leggi(cartella / f"decisione_{numero_turno}.json"))
    diario = come_dict(leggi(cartella / f"diario_{numero_turno}.json"))
    cer = come_dict(obs.get("cer"))
    ultimo_turno = come_dict(cer.get("last_tick"))
    membri = [membro for membro in come_lista(cer.get("members")) if isinstance(membro, dict)]
    da_inizio_anno = _solo_numeri(come_dict(cer.get("year_to_date")))
    entrati, usciti = ultimo_turno.get("entrati"), come_lista(ultimo_turno.get("usciti"))   # entrati: lista o numero
    offerte = come_lista(decisione.get("offerte"))
    campagne = come_lista(decisione.get("campagne"))
    mercato = come_dict(obs.get("market"))
    motivazione_gemini = ""
    if diario.get("gemini"):
        motivazione_gemini = testo(come_dict(diario.get("gemini")).get("motivazione"), 300)
    return {
        "tick": int(numero(obs.get("tick"))),
        "inizio": testo(obs.get("tick_start"), 30),
        "cassa": numero(cer.get("cash_cents"), -math.inf) / 100,
        "debito": numero(cer.get("debt_cents")) / 100,
        "fido": numero(come_dict(obs.get("limits")).get("fido_eur"), default=FIDO_SE_MANCA_EUR),
        "membri": len(membri),
        "membri_per_tipo": dict(Counter(testo(membro.get("type"), 40) for membro in membri)),
        "kwp": round(sum(numero(membro.get("kwp"), 0, KWP_MAX_PER_MEMBRO) for membro in membri), 1),
        "ytd": da_inizio_anno,
        "sociale_minimo_mancante": round(max(0.0, sociale_minimo(obs) - numero(decisione.get("sociale_eur"))), 2),
        "entrati": len(entrati) if isinstance(entrati, list) else int(numero(entrati)),
        "usciti": len(usciti),
        "motivi_uscita": [testo(come_dict(uscito).get("motivo")) for uscito in usciti][:MOTIVI_USCITA_MAX],
        "esito_offerte": testo(ultimo_turno.get("offerte"), 300),
        "esito_campagne": testo(ultimo_turno.get("campagne"), 300),
        "candidati": len(come_lista(mercato.get("candidates"))),
        "listino_nostro": listino_di(decisione.get("listino") or cer.get("listino")),
        "listino_altri": media_altri(come_lista(mercato.get("cers"))),
        "dec_sociale": numero(decisione.get("sociale_eur")),
        "dec_offerte": len(offerte),
        "dec_offerte_eur": round(sum(numero(come_dict(offerta).get("bonus_eur")) for offerta in offerte), 2),
        "dec_campagne": len(campagne),
        "dec_campagne_eur": round(_spesa_campagne_eur(campagne), 2),
        "fonte": testo(diario.get("fonte") or ("?" if not decisione else "codice"), 20),
        "note": [testo(nota) for nota in come_lista(diario.get("note"))],
        "gemini": motivazione_gemini,
        "errore": testo(diario.get("gemini_errore") or diario.get("errore") or "", 200),
        **energia(membri),
    }


def manche() -> list[dict]:
    """Le partite registrate, dalla più recente: id, numero di turni e data dell'ultima modifica."""
    if not REGISTRAZIONI.is_dir():
        return []
    elenco = [{"id": cartella.name, "turni": len(list(cartella.glob("tick_*.json"))), "agg": cartella.stat().st_mtime}
              for cartella in REGISTRAZIONI.iterdir() if cartella.is_dir()]
    return sorted(elenco, key=lambda partita: -partita["agg"])


def dati_manche(id_manche: str) -> dict | None:
    """Tutti i turni di una partita più i dati di match_start; None se l'id non è ammesso o la cartella non c'è."""
    cartella = REGISTRAZIONI / id_manche
    if not NOME_OK.fullmatch(id_manche) or not cartella.is_dir():
        return None
    match_start = come_dict(leggi(cartella / "match_start.json"))
    righe = (turno(cartella, file_osservazione) for file_osservazione in sorted(cartella.glob("tick_*.json")))
    turni = [riga for riga in righe if riga]
    return {"id": id_manche, "n_ticks": match_start.get("n_ticks"), "kind": testo(match_start.get("kind", ""), 30),
            "timeout_s": match_start.get("timeout_s"), "turni": turni}


class Gestore(BaseHTTPRequestHandler):
    """Serve la pagina del cruscotto e le due API in sola lettura."""

    def do_GET(self):  # noqa: N802
        if self.path in ("/", "/index.html"):
            return self.invia(200, (QUI / "cruscotto.html").read_bytes(), "text/html; charset=utf-8")
        if self.path == "/api/manche":
            return self.json(manche())
        if self.path.startswith("/api/manche/"):
            dati = dati_manche(self.path.rsplit("/", 1)[1])
            return self.json(dati) if dati else self.invia(404, b"{}", "application/json")
        self.invia(404, b"non trovato", "text/plain")

    def json(self, dati):
        """Risponde 200 con i dati in JSON."""
        self.invia(200, json.dumps(dati, ensure_ascii=False).encode(), "application/json")

    def invia(self, codice: int, corpo: bytes, tipo: str):
        """Manda la risposta intera, che il browser non deve tenere in cache."""
        self.send_response(codice)
        self.send_header("Content-Type", tipo)
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(corpo)

    def log_message(self, *argomenti):
        pass  # niente riga di log per ogni richiesta del browser


if __name__ == "__main__":
    print(f"cruscotto su http://127.0.0.1:{PORTA}  (registrazioni: {REGISTRAZIONI})")
    ThreadingHTTPServer(("127.0.0.1", PORTA), Gestore).serve_forever()
