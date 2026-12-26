"""Versioned local runs. Each write compares the session head inside one transaction."""
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4

from backend.app.schemas.api import SessionView

SESSION_DB = Path(__file__).resolve().parents[3] / "data" / "sessions.sqlite3"


class StaleRun(Exception):
    def __init__(self, current):
        self.current = current


class SessionStore:
    def __init__(self, path=SESSION_DB):
        self.path = Path(path)

    @contextmanager
    def transaction(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS runs(
                run_id TEXT PRIMARY KEY, session_id TEXT, version INTEGER, body TEXT,
                UNIQUE(session_id, version))""")
            yield db

    @staticmethod
    def _head(db, session_id):
        row = db.execute("SELECT body FROM runs WHERE session_id=? ORDER BY version DESC LIMIT 1",
                         (session_id,)).fetchone()
        return SessionView.model_validate_json(row[0]) if row else None

    def current(self, session_id):
        if self.path.exists():
            with self.transaction() as db:
                return self._head(db, session_id)

    def run(self, run_id):
        if self.path.exists():
            with self.transaction() as db:
                row = db.execute("SELECT body FROM runs WHERE run_id=?", (run_id,)).fetchone()
                return SessionView.model_validate_json(row[0]) if row else None

    @staticmethod
    def _update(db, view):
        db.execute("UPDATE runs SET body=? WHERE run_id=?", (view.model_dump_json(), view.run_id))

    def start(self, view):
        with self.transaction() as db:
            old = self._head(db, view.session_id)
            if old:
                if old.run_id != view.parent_run_id or old.request_version + 1 != view.request_version:
                    raise StaleRun(old)
                retained = set(view.reuse.retained_task_ids) if view.reuse else set()
                prior = old.completed_tasks + (old.reuse.retained_task_ids if old.reuse else [])
                view.invalidated_tasks = [key for key in dict.fromkeys(prior) if key not in retained]
                if old.status == "running":
                    old.status, old.stop_reason = "cancelled", "superseded"
                    # Append the cancellation so clients past the dispatch cursor see it too.
                    latest = next(e for e in reversed(old.events) if e.trigger != "single_agent")
                    if latest.status == "running":
                        view.invalidated_tasks.append(latest.task_id)
                    old.events.append(latest.model_copy(update={
                        "seq": len(old.events) + 1, "event_id": uuid4().hex,
                        "sender": "scheduler", "recipient": "user", "trigger": "user_reply",
                        "action": "cancel", "status": "stale", "disposition": "rejected",
                        "evidence_refs": [], "result_ref": None,
                    }))
                    self._update(db, old)
            elif view.parent_run_id or view.request_version != 1:
                raise ValueError("Missing parent")
            db.execute("INSERT INTO runs VALUES (?,?,?,?)",
                       (view.run_id, view.session_id, view.request_version, view.model_dump_json()))

    def append(self, view, event, *, probe=False):
        with self.transaction() as db:
            old = self._head(db, view.session_id)
            if old.run_id != view.run_id or old.request_version != view.request_version:
                raise StaleRun(old)
            if not probe and old.status != "running":
                raise ValueError("Run already stopped")
            target = old if probe else view
            event.seq = len(old.events) + 1
            target.events = [*old.events, event]
            self._update(db, target)
