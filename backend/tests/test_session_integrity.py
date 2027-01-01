"""Exercise publication and snapshot consistency with synthetic SQLite only."""
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from threading import Event

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.orchestration import local
from backend.app.orchestration.store import SessionStore
from backend.app.schemas.api import LocalSession

MSG = "上海两人聚餐，甲喜欢本帮菜，乙喜欢安静，人均最多80元。"


@pytest.fixture
def paths(restaurant_sample, tmp_path):
    path, _, _ = restaurant_sample
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE metadata SET snapshot_id=?, source_type='dianping_snapshot'", (local.SNAPSHOT_ID,))
    return dict(snapshot_path=path, session_path=tmp_path / "sessions.db")


@pytest.mark.parametrize("supersede", [False, True])
def test_unverified_draft_stays_private(paths, monkeypatch, supersede):
    entered, release = Event(), Event()
    original = local.dispatch

    def hold(role, body, path):
        if role == "verification" and body.context.request_version == 2:
            assert body.recommendation.ranking
            entered.set()
            assert release.wait(10)
        return original(role, body, path)

    monkeypatch.setattr(local, "dispatch", hold)
    with TestClient(create_app(**paths)) as client, ThreadPoolExecutor(1) as pool:
        v = client.post("/api/sessions", json=dict(mode="local", message=MSG)).json()
        url = "/api/sessions/" + v["session_id"]
        future = pool.submit(client.post, url + "/messages",
                             json={"message": "人均最多100元", "request_version": 1})
        try:
            assert entered.wait(5)
            head = client.get(url).json()
            assert head["status"] == "running" and head["recommendation"] is None
            store = SessionStore(paths["session_path"])
            assert store.run(head["run_id"]).recommendation is None
            with closing(sqlite3.connect(store.path)) as db:
                raw, = db.execute("SELECT body FROM runs WHERE run_id=?", (head["run_id"],)).fetchone()
                assert json.loads(raw)["recommendation"] is None
            if supersede:
                new = client.post(url + "/messages", json={"message": "人均最多120元", "request_version": 2})
                assert new.json()["verification"]["verdict"] == "PASS"
        finally:
            release.set()
        response = future.result()
        if supersede:
            assert response.status_code == 409
            old = store.run(head["run_id"])
            assert old.status == "cancelled" and old.recommendation is None
        else:
            assert response.json()["verification"]["verdict"] == "PASS"
            assert client.get(url).json()["recommendation"]["ranking"]


def rewrite_review(path):
    with closing(sqlite3.connect(path)) as db, db:
        db.execute("UPDATE review SET content='完全不同的评论' WHERE review_id=2")
        db.execute("INSERT INTO review VALUES(998, 'unrelated', 1, ?)", ("x" * 8192,))


def test_same_owner_edited_review_is_not_historical_evidence(paths):
    with TestClient(create_app(**paths)) as client:
        v = client.post("/api/sessions", json=dict(mode="local", message=MSG)).json()
        url = f"/api/runs/{v['run_id']}/evidence/s80"
        assert client.get(url).status_code == 200
        rewrite_review(paths["snapshot_path"])
        response = client.get(url)
        assert response.status_code == 409 and response.json()["detail"] == "snapshot_changed"


def test_snapshot_changes_after_audit_before_publication(paths, monkeypatch):
    original = local.dispatch

    def change_after_check(role, body, path):
        result = original(role, body, path)
        if role == "verification":
            assert result.data.verdict == "PASS"
            rewrite_review(path)
        return result

    monkeypatch.setattr(local, "dispatch", change_after_check)
    store = SessionStore(paths["session_path"])
    view = local.run_session(store, LocalSession(mode="local", message=MSG), path=paths["snapshot_path"])
    assert view.status == "failed" and view.stop_reason == "snapshot_changed"
    assert view.recommendation is None and view.verification is None
    assert store.current(view.session_id) == view


def test_reads_with_reserved_writer_see_committed_data(paths, monkeypatch):
    store = SessionStore(paths["session_path"])
    view = local.run_session(store, LocalSession(mode="local", message=MSG), path=paths["snapshot_path"])
    connect = sqlite3.connect

    def no_wait(*args, **kwargs):
        return connect(*args, **dict(kwargs, timeout=0))

    monkeypatch.setattr(sqlite3, "connect", no_wait)
    with store.transaction() as db:
        db.execute("UPDATE runs SET body='uncommitted'")
        assert store.current(view.session_id) == store.run(view.run_id) == view
        assert store.events(view.run_id) == view.events
        db.rollback()


def test_readers_ignore_legacy_drafts_and_validate_event_context(paths):
    store = SessionStore(paths["session_path"])
    view = local.run_session(store, LocalSession(mode="local", message=MSG), path=paths["snapshot_path"])
    view.status, view.verification = "running", None
    assert view.recommendation is not None
    with store.transaction() as db:
        db.execute("UPDATE runs SET body=?", (view.model_dump_json(),))
    assert store.run(view.run_id).recommendation is None
    assert store.current(view.session_id).recommendation is None
    assert store.events(view.run_id) == view.events
    view.events[0].session_id = "other"
    with store.transaction() as db:
        db.execute("UPDATE runs SET body=?", (view.model_dump_json(),))
    with pytest.raises(ValueError, match="Mixed event contexts"):
        store.events(view.run_id)


def test_reads_do_not_initialize_database(paths):
    store = SessionStore(paths["session_path"])
    assert store.current("missing") is store.run("missing") is store.events("missing") is None
    assert not store.path.exists()
    store.path.touch()
    assert store.events("missing") is None
    assert store.path.stat().st_size == 0


def test_evidence_uses_one_snapshot_connection(paths, monkeypatch):
    connect = sqlite3.connect
    opens = []

    def track(database, *args, **kwargs):
        if str(database).startswith(paths["snapshot_path"].resolve().as_uri()):
            opens.append(database)
        return connect(database, *args, **kwargs)

    with TestClient(create_app(**paths)) as client:
        v = client.post("/api/sessions", json=dict(mode="local", message=MSG)).json()
        monkeypatch.setattr(sqlite3, "connect", track)
        detail = client.get(f"/api/runs/{v['run_id']}/evidence/s80").json()
        assert len(detail["reviews"]) >= 2 and len(opens) == 1


def test_evidence_index_is_scoped_to_committed_body(paths):
    store = SessionStore(paths["session_path"])
    view = local.run_session(store, LocalSession(mode="local", message=MSG), path=paths["snapshot_path"])
    first = store.evidence(view.run_id)
    assert first is not None and first is store.evidence(view.run_id)
    assert not hasattr(first, "request")
    assert store.evidence("unknown") is None
    view.status = "failed"
    with store.transaction() as db:
        db.execute("UPDATE runs SET body=?", (view.model_dump_json(),))
        assert store.evidence(view.run_id) is first
    assert store.evidence(view.run_id) is None
