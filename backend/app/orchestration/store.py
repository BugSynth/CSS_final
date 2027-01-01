"""Versioned local runs. Each write compares the session head inside one transaction."""
import sqlite3
from hashlib import sha256
from threading import Lock
from contextlib import closing, contextmanager
from pathlib import Path
from uuid import uuid4

from pydantic import BaseModel, model_validator

from backend.app.schemas.api import SessionView
from backend.app.schemas.contracts import RunEvent, validate_run_events

HEAD = "SELECT body FROM runs WHERE session_id=? ORDER BY version DESC LIMIT 1"
BY_ID = "SELECT body FROM runs WHERE run_id=?"
SESSION_DB = Path(__file__).resolve().parents[3] / "data" / "sessions.sqlite3"


class _RunLog(BaseModel):
    """Skip rebuilding the entire recommendation graph on every event poll."""
    run_id: str
    request_version: int
    session_id: str
    snapshot_id: str
    status: str
    events: list[RunEvent]

    @model_validator(mode="after")
    def check_context(self):
        validate_run_events(self)
        return self


class EvidenceIndex:
    """Read-only projection of one verified run. Never cache review text or a user transcript."""

    def __init__(self, view):
        self.snapshot_id = view.snapshot_id
        self.snapshot_revision = view.snapshot_revision
        self.shops = {c.business_id: c for c in view.insights.candidates}
        self.tasks = [key for key in view.completed_tasks if key not in view.invalidated_tasks]
        self.reuse = view.reuse
        self.reviews = {}
        self.aspects = {}
        self.direct = any(hasattr(f, "positive") for f in view.insights.review_features)
        self.cited = {}
        rec = view.recommendation
        self.mappable = {d.business_id: pending for group, pending in ((rec.ranking, False), (rec.pending, True))
                         for d in group if d.business_id in self.shops}
        self.allergy = {d.business_id: d.allergy for d in rec.pending if d.allergy}
        for group in (rec.ranking, rec.pending, rec.rejected):
            for decision in group:
                if decision.business_id in self.shops:
                    self.cited.setdefault(decision.business_id, set()).update(decision.evidence_refs)
        for e in view.insights.evidence:
            if e.field == "content" and e.review_id is not None:
                self.reviews.setdefault(e.business_id, []).append(e)
        for feature in view.insights.review_features:
            for ref in feature.evidence_refs:
                if ref in self.cited.get(feature.business_id, ()):
                    self.aspects.setdefault((feature.business_id, ref), set()).add(feature.aspect)


class StaleRun(Exception):
    def __init__(self, current):
        self.current = current


class SessionStore:
    def __init__(self, path=SESSION_DB):
        self.path = Path(path)
        self._index_lock = Lock()
        self._index = None

    @contextmanager
    def transaction(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=10)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS runs(
                run_id TEXT PRIMARY KEY, session_id TEXT, version INTEGER, body TEXT,
                UNIQUE(session_id, version))""")
            yield db

    def _body(self, query, key):
        if not self.path.exists():
            return None
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True, timeout=10)) as db:
            # A first writer may have created the file without committing its schema yet.
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='runs'").fetchone():
                return None
            row = db.execute(query, (key,)).fetchone()
        return row[0] if row else None

    def evidence(self, run_id):
        # Compare the committed body even on a cache hit. A probe or status update
        # may change it without changing the run id. No lock is held during SQL.
        body = self._body("SELECT CAST(body AS BLOB) FROM runs WHERE run_id=?", run_id)
        if body is None:
            return None
        key = (run_id, sha256(body).digest())
        with self._index_lock:
            if self._index and self._index[0] == key:
                return self._index[1]
            view = SessionView.model_validate_json(body)
            if (view.run_id != run_id or not view.insights or not view.recommendation
                    or view.status not in ("completed", "waiting") or not view.verification
                    or view.verification.verdict != "PASS"):
                return None
            index = EvidenceIndex(view)
            self._index = (key, index)
            return index

    def _read(self, query, key, model=SessionView):
        body = self._body(query, key)
        if body is None:
            return None
        result = model.model_validate_json(body)
        # Older interrupted sessions may still have a draft in the stored body.
        if isinstance(result, SessionView) and result.recommendation is not None and (
                result.status not in ("completed", "waiting") or not result.verification
                or result.verification.verdict != "PASS"):
            result.recommendation = None
        return result

    def current(self, session_id):
        return self._read(HEAD, session_id)

    def run(self, run_id):
        return self._read(BY_ID, run_id)

    def events(self, run_id):
        log = self._read(BY_ID, run_id, _RunLog)
        return log.events if log else None

    @staticmethod
    def _update(db, view):
        db.execute("UPDATE runs SET body=? WHERE run_id=?", (view.model_dump_json(), view.run_id))

    def start(self, view):
        with self.transaction() as db:
            row = db.execute(HEAD, (view.session_id,)).fetchone()
            if row:
                old = SessionView.model_validate_json(row[0])
                if old.run_id != view.parent_run_id or old.request_version + 1 != view.request_version:
                    raise StaleRun(old)
                retained = set(view.reuse.retained_task_ids) if view.reuse else set()
                prior = old.completed_tasks + (old.reuse.retained_task_ids if old.reuse else [])
                view.invalidated_tasks = [key for key in dict.fromkeys(prior) if key not in retained]
                if old.status == "running":
                    old.recommendation = None
                    old.status, old.stop_reason = "cancelled", "superseded"
                    # Append the cancellation so clients past the dispatch cursor see it too.
                    latest = next(e for e in reversed(old.events)
                                  if e.trigger != "single_agent" and not e.trigger.startswith("dsh/"))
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
        self.append_many(view, [event], probe=probe)

    def append_many(self, view, events, *, probe=False):
        """Commit frames returned together by one role under a single head check."""
        events = list(events)
        if not events:
            return
        with self.transaction() as db:
            row = db.execute(HEAD, (view.session_id,)).fetchone()
            if row is None:
                raise ValueError("Missing session")
            old = (SessionView if probe else _RunLog).model_validate_json(row[0])
            if old.run_id != view.run_id or old.request_version != view.request_version:
                raise StaleRun(old if probe else SessionView.model_validate_json(row[0]))
            if not probe and old.status != "running":
                raise ValueError("Run already stopped")
            target = old if probe else view
            for seq, event in enumerate(events, len(old.events) + 1):
                event.seq = seq
            target.events = [*old.events, *events]
            self._update(db, target)
