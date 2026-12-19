"""Una sola chiamata a Gemini con le impostazioni del .env: .venv/bin/python strumenti/prova_gemini.py"""
import asyncio
import os
from pathlib import Path

from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

vertex = os.environ.get("GOOGLE_GENAI_USE_VERTEXAI", "0").lower() in ("1", "true")
print("modello:", os.environ.get("ARENA_MODEL", "(predefinito)"))
if vertex:
    print("modo: Vertex AI")
    print("  progetto:", os.environ.get("GOOGLE_CLOUD_PROJECT") or "MANCA")
    print("  location:", os.environ.get("GOOGLE_CLOUD_LOCATION") or "MANCA (deve essere global)")
    chiave = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS", "")
    print("  file chiave:", chiave or "MANCA", "" if not chiave else ("(trovato)" if Path(chiave).is_file() else "(NON ESISTE)"))
else:
    print("modo: chiave API", "(presente)" if os.environ.get("GOOGLE_API_KEY") else "(MANCA GOOGLE_API_KEY)")

from google import genai  # noqa: E402


async def main():
    client = genai.Client()
    r = await client.aio.models.generate_content(
        model=os.environ.get("ARENA_MODEL", "gemini-3.5-flash"), contents="Rispondi solo: ok")
    print("risposta:", (r.text or "").strip())
    print("token:", r.usage_metadata.prompt_token_count, "in,", r.usage_metadata.candidates_token_count, "out")


try:
    asyncio.run(main())
    print("Gemini FUNZIONA")
except Exception as e:  # noqa: BLE001
    print("ERRORE:", type(e).__name__, str(e)[:500])
