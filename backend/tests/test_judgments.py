"""Counterfactuals change a role decision, never a score or a verdict."""
import json
from types import SimpleNamespace

import pytest

from backend.app.harness.judgments import choices, member_refs, select
from backend.app.orchestration import local
from backend.app.orchestration.store import SessionStore
from backend.app.schemas.api import LocalSession
from backend.app.schemas.contracts import Judgment
from experiments import current_pairs, runner
from experiments.judgment_pairs import gap_fixture


@pytest.mark.parametrize("reply", ['{"pick":true}', '{"pick":-1}', '{"pick":1}',
                                   '{"pick":0,"score":100}', 'ok', '[]', 'null'])
def test_invalid_pick_never_schedules(reply):
    assert select(reply, [Judgment(action="expand", basis="gap")]).action == "invalid"


@pytest.mark.parametrize("strategy", ["dynamic", "fixed"])
@pytest.mark.parametrize("pick", [0, 1])
def test_one_shop_expansion(tmp_path, monkeypatch, strategy, pick):
    plan = json.loads(runner.PLAN.read_bytes())
    path = tmp_path / "sample.db"
    runner.snapshot(path, plan)
    gap_fixture(path, plan["snapshot_id"])
    dispatch = local.dispatch

    def choose(role, body, path):
        result = dispatch(role, body, path)
        if role == "restaurant":
            options = list(choices(SimpleNamespace(role=role, body=body, search=body._search,
                                  output=result, skills=["review-counterexamples"])))
            if body._search.expand_shop:
                assert body._handoff.action == "expand"
                assert all(o.action != "expand" for o in options)
            result.judgment = options[0 if body._search.expand_shop else pick]
        return result

    monkeypatch.setattr(local, "dispatch", choose)
    store = SessionStore(tmp_path/"run.db")
    view = local.run_session(store, LocalSession(mode="local", strategy=strategy,
                             message=current_pairs.CASES["normal"][0][0]), path=path,
                             snapshot_id=plan["snapshot_id"])
    assert view.verification.verdict == "PASS"
    assert view.status == ("completed" if pick else "waiting")
    assert len(view.recommendation.ranking) == pick
    assert sum(e.trigger == "evidence_gap" and e.sender == "scheduler" for e in view.events) == pick
    assert store.run(view.run_id).events == view.events
    if pick:
        assert view.recommendation.ranking[0].business_id == "s80"
        assert len(view.invalidated_tasks) == 1
        assert view.usage.attempts[2].role == ("restaurant" if strategy == "dynamic" else "requirement")


def test_member_interval_uses_matching_shop_and_member():
    def match(key, name, ref):
        return SimpleNamespace(business_id=key, member_id=name, evidence_refs=[ref])
    insights = SimpleNamespace(matches=[match("s1", "甲", "a"), match("s2", "乙", "b"),
                                       match("s1", "乙", "c"), match("s1", "乙", "uncited")])
    turn = SimpleNamespace(body=SimpleNamespace(insights=insights))
    shop = SimpleNamespace(business_id="s1", evidence_refs=["city", "a", "b", "c"])
    assert member_refs(turn, shop, "乙") == ["c"]
    assert member_refs(turn, shop) == ["a", "c"]


@pytest.mark.parametrize("text", ['{"pick":1}', '```json\n{"pick":1}\n```'])
def test_pick_resolves_exactly_one_local_option(text):
    options = [Judgment(action="focus", basis="first"), Judgment(action="expand", basis="second")]
    assert select(text, options) is options[1]


@pytest.mark.parametrize(("text", "reason"), [
    ("", "空回复"),
    ('private {"pick":0}', "JSON 格式错误"),
    ('{"pick":0,"pick":1}', "唯一"),
    ('{"pick":"private"}', "不是整数"),
    ('{"pick":true}', "不是整数"),
    ('{"pick":2}', "超出"),
    ('```json\n{"pick":0}\n```\nprivate', "JSON 格式错误"),
])
def test_bad_pick_explains_failure_without_copying_reply(text, reason):
    result = select(text,[Judgment(action="focus",basis="first"),Judgment(action="expand",basis="second")])
    assert result.action == "invalid" and reason in result.basis
    assert "private" not in result.basis and not result.refs and result.repair_role is None
