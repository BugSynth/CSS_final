"""Opt-in NDJSON representation for the two session POSTs."""
import asyncio
import json
import os

from fastapi.responses import StreamingResponse

from backend.app.harness import dsh
from backend.app.harness.llm import ModelError
from backend.app.orchestration.local import run_session
from backend.app.orchestration.progress import sink
from backend.app.orchestration.store import StaleRun

MEDIA_TYPE = "application/x-ndjson"


def configured_model():
    if os.getenv("ENABLE_DSH") == "1" and dsh.CLI.is_file():
        try:
            if dsh.api_key():
                return dsh.MODEL_SETTINGS["model"]
        except (OSError, RuntimeError, ValueError):
            pass
    return "off"


def stream_session(store, body, previous, path):
    async def lines():
        queue = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def send(payload):
            loop.call_soon_threadsafe(queue.put_nowait, json.dumps(payload) + "\n")

        def run():
            token = sink.set(send)
            try:
                view = run_session(store, body, previous, path=path)
                # Only the normal session response can carry a verified recommendation.
                final = '{"phase":"result","view":' + view.model_dump_json() + '}\n'
                loop.call_soon_threadsafe(queue.put_nowait, final)
            except StaleRun:
                send({"phase": "error", "code": "stale_context"})
            except ModelError as exc:
                send({"phase": "error", "code": str(exc)})
            except (ValueError, ArithmeticError):
                send({"phase": "error", "code": "invalid_local_input"})
            except Exception:
                send({"phase": "error", "code": "session_failed"})
            finally:
                sink.reset(token)
                loop.call_soon_threadsafe(queue.put_nowait, None)

        # Keep role calls off the event loop. No replays on a disconnected client.
        task = loop.run_in_executor(None, run)
        while (line := await queue.get()) is not None:
            yield line
        await task

    return StreamingResponse(lines(), status_code=200 if previous else 201, media_type=MEDIA_TYPE,
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})
