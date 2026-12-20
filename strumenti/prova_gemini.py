"""Una sola chiamata a Gemini con le impostazioni del .env: .venv/bin/python strumenti/prova_gemini.py

Prima stampa la configurazione che trova (modello, Vertex AI o chiave API, cosa manca), poi fa la chiamata e
dice se Gemini funziona. Serve a controllare le credenziali prima della gara.
"""
import asyncio
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

MODELLO_SE_MANCA = "gemini-3.5-flash"   # usato per la chiamata se ARENA_MODEL non c'è
ERRORE_MAX_CARATTERI = 500


def stampa_configurazione() -> None:
    """Dice quale modello e quali credenziali verranno usate, e cosa manca."""
    vertex = os.environ.get("GOOGLE_GENAI_USE_VERTEXAI", "0").lower() in ("1", "true")
    print("modello:", os.environ.get("ARENA_MODEL", "(predefinito)"))
    if vertex:
        print("modo: Vertex AI")
        print("  progetto:", os.environ.get("GOOGLE_CLOUD_PROJECT") or "MANCA")
        print("  location:", os.environ.get("GOOGLE_CLOUD_LOCATION") or "MANCA (deve essere global)")
        file_chiave = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "")
        if not file_chiave:
            stato_del_file = ""
        else:
            stato_del_file = "(trovato)" if Path(file_chiave).is_file() else "(NON ESISTE)"
        print("  file chiave:", file_chiave or "MANCA", stato_del_file)
    else:
        print("modo: chiave API", "(presente)" if os.environ.get("GOOGLE_API_KEY") else "(MANCA GOOGLE_API_KEY)")


async def chiama(genai) -> None:
    """Una chiamata minima: stampa la risposta e i token usati. `genai` è il modulo google.genai."""
    client = genai.Client()
    risposta = await client.aio.models.generate_content(
        model=os.environ.get("ARENA_MODEL", MODELLO_SE_MANCA), contents="Rispondi solo: ok")
    print("risposta:", (risposta.text or "").strip())
    consumo = risposta.usage_metadata
    print("token:", consumo.prompt_token_count, "in,", consumo.candidates_token_count, "out")


def main() -> None:
    """Stampa la configurazione, fa la chiamata e dice com'è andata."""
    stampa_configurazione()
    # import dopo la stampa: se la libreria non si carica, la configurazione si è già vista
    from google import genai
    try:
        asyncio.run(chiama(genai))
        print("Gemini FUNZIONA")
    except Exception as errore:  # noqa: BLE001
        print("ERRORE:", type(errore).__name__, str(errore)[:ERRORE_MAX_CARATTERI])


if __name__ == "__main__":
    main()
