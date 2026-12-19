"""Arena finta WebSocket: 2 manche, chiude la connessione a meta' della prima per provare la riconnessione,
rimanda il turno aperto con resumed=true, valida ogni decisione con il validatore severo.
Uso: python -I arena_finta.py <porta> <report.json>"""
import asyncio
import json
import sys
import time
from pathlib import Path

import websockets

sys.path.insert(0, str(Path(__file__).parent))
from fixtures import scenari  # noqa: E402
from validatore import valida  # noqa: E402

PORTA, REPORT = int(sys.argv[1]), Path(sys.argv[2])
TIMEOUT = 4.0
SCEN = scenari()
stato = {"connessioni": 0, "hello": [], "decisioni": [], "errori": [], "nonce": set(), "drop_fatto": False,
         "resumed_risposto": False, "match": [], "usage": 0}
evento_fine = asyncio.Event()


async def gestisci(ws):
    stato["connessioni"] += 1
    hello = json.loads(await asyncio.wait_for(ws.recv(), 5))
    stato["hello"].append(hello.get("type"))
    if hello.get("token") != "cer_test_token":
        await ws.send(json.dumps({"type": "error", "code": 401, "message": "token"}))
        return
    await ws.send(json.dumps({"type": "welcome"}))
    for match_id in ("manche_A", "manche_B"):
        if match_id in stato["match"] and match_id != stato.get("in_corso"):
            continue
        stato["in_corso"] = match_id
        await ws.send(json.dumps({"type": "match_start", "match_id": match_id, "kind": "practice", "n_ticks": len(SCEN),
                                  "calendar": [], "timeout_s": TIMEOUT, "limits": SCEN[0]["limits"],
                                  "max_decision_bytes": 524288}))
        inizio = stato.get(f"next_{match_id}", 0)
        for t in range(inizio, len(SCEN)):
            obs = dict(SCEN[t]); obs["match_id"] = match_id; obs["tick"] = t
            resumed = stato.pop("resume_tick", None) == (match_id, t)
            now = time.time()
            await ws.send(json.dumps({"type": "tick", "match_id": match_id, "tick": t, "deadline_ts": now + TIMEOUT,
                                      "server_ts": now, "resumed": resumed, "observation": obs}))
            if match_id == "manche_A" and t == 4 and not stato["drop_fatto"]:
                stato["drop_fatto"] = True
                stato["resume_tick"] = (match_id, t)
                stato[f"next_{match_id}"] = t
                await asyncio.sleep(0.05)
                await ws.close()           # stacco di rete simulato
                return
            accettata = False
            try:
                while True:
                    resto = now + TIMEOUT - time.time()
                    raw = await asyncio.wait_for(ws.recv(), max(0.01, resto))
                    m = json.loads(raw)
                    d = m.get("decision", {})
                    e = valida(d, obs, con_sdk=True)
                    if d.get("tick") != t:
                        e.append(f"tick sbagliato {d.get('tick')} != {t}")
                    if d.get("nonce") in stato["nonce"]:
                        e.append("nonce riusato")
                    stato["nonce"].add(d.get("nonce"))
                    if "usage" in d:
                        stato["usage"] += 1
                    stato["decisioni"].append({"match": match_id, "tick": t, "resumed": resumed, "errori": e,
                                               "ms": round((time.time() - now) * 1000)})
                    if resumed:
                        stato["resumed_risposto"] = True
                    await ws.send(json.dumps({"type": "ack", "tick": t, "accepted": not e, "late": False, "errors": e}))
                    accettata = not e
                    break
            except asyncio.TimeoutError:
                stato["errori"].append(f"{match_id} turno {t}: nessuna risposta")
            await ws.send(json.dumps({"type": "tick_closed", "tick": t, "accepted": accettata,
                                      "status": "ok" if accettata else "autopilota", "missed_ticks": 0}))
        await ws.send(json.dumps({"type": "match_end", "match_id": match_id}))
        stato["match"].append(match_id)
    evento_fine.set()
    await asyncio.sleep(1)


async def main():
    async with websockets.serve(gestisci, "127.0.0.1", PORTA):
        try:
            await asyncio.wait_for(evento_fine.wait(), 120)
        except asyncio.TimeoutError:
            stato["errori"].append("timeout globale")
    stato["nonce"] = len(stato["nonce"])
    REPORT.write_text(json.dumps(stato, indent=1))


asyncio.run(main())
