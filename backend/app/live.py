"""Opt-in NDJSON representation for the two session POSTs."""
import asyncio
import json
import os
from threading import Lock

from fastapi.responses import StreamingResponse

from backend.app.harness import dsh
from backend.app.harness.llm import ModelError
from backend.app.orchestration.local import run_session
from backend.app.orchestration.progress import sink
from backend.app.orchestration.store import StaleRun

MEDIA_TYPE = "application/x-ndjson"


# The worker can outlive a disconnected streaming client. Hold its reservation
# through the last role, without holding the lock during model calls.
_settings_lock = Lock()
_generation = 0
_active = 0


def settings_generation():
    with _settings_lock:
        return _generation


def change_settings(key, enabled):
    global _generation
    with _settings_lock:
        if _active:
            return False
        dsh.workbench_key = key
        os.environ["ENABLE_DSH"] = "1" if enabled else "0"
        _generation += 1
        return True


def model_worker(generation, fn, *args, **kwargs):
    global _active
    with _settings_lock:
        if generation != _generation or os.getenv("ENABLE_DSH") != "1":
            raise ModelError("model_unavailable")
        _active += 1
    try:
        return fn(*args, **kwargs)
    finally:
        with _settings_lock:
            _active -= 1


def configured_model():
    if os.getenv("ENABLE_DSH") == "1" and dsh.CLI.is_file() and dsh.resolve_node():
        try:
            if dsh.api_key():
                return dsh.MODEL_SETTINGS["model"]
        except (OSError, RuntimeError, ValueError):
            pass
    return "off"


_pending_turns = set()


def run_model_session(generation, store, body, previous, path):
    # Reserve the parent run before paying for parsing. The database version
    # check still guards commits, including writers outside this process.
    if previous is None:
        return model_worker(generation, run_session, store, body, previous, path=path)
    key = (store.path, previous.run_id)
    with _settings_lock:
        if key in _pending_turns:
            raise StaleRun(previous)
        _pending_turns.add(key)
    try:
        current = store.current(previous.session_id)
        if not current or current.run_id != previous.run_id:
            raise StaleRun(current or previous)
        return model_worker(generation, run_session, store, body, previous, path=path)
    finally:
        with _settings_lock:
            _pending_turns.discard(key)


def stream_session(store, body, previous, path, generation):
    async def lines():
        queue = asyncio.Queue()
        loop = asyncio.get_running_loop()

        def send(payload):
            loop.call_soon_threadsafe(queue.put_nowait, json.dumps(payload) + "\n")

        def run():
            token = sink.set(send)
            try:
                view = run_model_session(generation, store, body, previous, path)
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
