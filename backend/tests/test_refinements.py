"""Post-release regressions for grouped requests, diagnostics and bounded work."""
from backend.tests.test_requirement import ask


def test_conjunctions_keep_each_direction_and_limit():
    result = ask("上海两人，甲喜欢本帮菜但不喜欢辣，乙喜欢清淡且不吃火锅，人均最多100元")
    a, b = result.data.members
    assert a.preferences == {"本帮菜": 1} and a.dislikes == ["辣"]
    assert b.preferences == {"清淡": 1} and b.restrictions == ["不吃火锅"]
    assert result.data.max_avg_cost_cny == 100
    assert result.next_actions == ["restaurant"]


def test_grouped_names_do_not_leak_to_others_or_previous_turn():
    first = ask("上海三人，甲喜欢本帮菜，乙喜欢安静，丙喜欢火锅").data
    result = ask("甲和乙都不吃火锅，丙喜欢清淡但不喜欢辣", first)
    a, b, c = result.data.members
    assert a.restrictions == b.restrictions == ["不吃火锅"]
    assert c.restrictions == [] and c.dislikes == ["辣"]
    assert c.preferences == {"火锅": 1, "清淡": 1}
    assert all(not m.restrictions for m in first.members)


def test_allergy_and_preference_are_both_preserved():
    a, b, c = ask("上海三人，甲、乙都对花生和虾过敏，但喜欢安静，丙喜欢清淡").data.members
    assert a.restrictions == b.restrictions == ["花生过敏", "虾过敏"]
    assert a.preferences == b.preferences == {"安静": 1}
    assert c.preferences == {"清淡": 1} and not c.restrictions


def test_hard_alternatives_ask_only_when_all_excluded():
    first = ask("上海两人，只考虑火锅或川菜，甲不吃火锅")
    assert first.next_actions == ["restaurant"]
    assert first.data.required_cuisines == ["火锅", "川菜"]
    assert first.data.members[0].restrictions == ["不吃火锅"]
    assert ask("乙不吃川菜", first.data).next_actions == ["ask_user"]
    assert ask("上海两人，只吃火锅，甲不吃火锅").next_actions == ["ask_user"]


def test_multiple_named_subjects_without_punctuation():
    a, b = ask("上海，小王和小李都喜欢安静但小李不喜欢火锅").data.members
    assert a.member_id == "小王" and b.member_id == "小李"
    assert a.preferences == b.preferences == {"安静": 1}
    assert a.dislikes == [] and b.dislikes == ["火锅"]


def test_runner_identifies_failed_role_without_exporting_provider_text(monkeypatch):
    import json
    from experiments import runner
    from backend.app.harness.llm import ModelError

    def agent(role, prompt, **kwargs):
        if role == "requirement":
            return json.dumps({"city": "上海", "members": []}), []
        raise runner.dsh.HarnessError("model_process_closed")

    monkeypatch.setenv("ENABLE_DSH", "1")
    monkeypatch.setattr(runner.dsh, "run_agent", agent)
    report, usage = runner.replay("dsh", allow_paid=True, cross_store_only=True)
    for row in report["runs"]:
        assert "v1.restaurant.model_process_closed" in row["failures"]
        assert row["turns"][0]["events"][-1]["trigger"] == "model_process_closed"
        assert row["turns"][0]["top"] is None
    assert all(c["model_calls"] is None for c in usage["runs"])
    assert str(ModelError("untrusted provider message")) == "model_unavailable"


def test_invalid_model_frames_are_classified_without_logging_payload():
    from io import StringIO
    from types import SimpleNamespace
    import pytest
    from backend.app.harness import dsh

    for text, reason in [
        ("", "model_process_closed"),
        ('{"id":1,"error":{"message":"sensitive"}}', "model_rpc_error"),
        ('{"method":"session.event","params":{"event":{"type":"tool/call"}}}', "invalid_model_frame"),
        ("sensitive", "invalid_model_frame"),
    ]:
        proc = SimpleNamespace(stdin=StringIO(), stdout=StringIO(text))
        with pytest.raises(dsh.HarnessError) as exc:
            dsh.rpc(proc, 1, "initialize", {}, [])
        assert str(exc.value) == reason


def test_usage_deduplicates_partial_messages_without_id_collision():
    from time import perf_counter_ns
    from types import SimpleNamespace
    from backend.app.schemas.api import RunUsage
    from backend.app.orchestration.usage import record

    ctx = SimpleNamespace(task_id="one", attempt=1)
    usage = RunUsage()
    frames = [{"type": "assistant/message", "data": {"message": {"id": key}, "usage": stats}}
              for key, stats in [(None, dict(inputTokens=2, outputTokens=3)),
                                 (0, dict(inputTokens=4)), (0, dict(outputTokens=5)), (0, None)]]
    record(usage, ctx, "restaurant", "dsh", frames, perf_counter_ns())
    assert (usage.model_calls, usage.input_tokens, usage.output_tokens) == (2, 6, 8)


def test_batch_preserves_probe_and_rejects_stale_writer(tmp_path):
    import pytest
    from backend.app.orchestration import local
    from backend.app.orchestration.store import SessionStore, StaleRun
    from backend.app.schemas.api import LocalSession, UserMessage

    store = SessionStore(tmp_path / "sessions.db")
    view = local.run_session(store, LocalSession(mode="local", message="上海"))
    def event(name):
        return view.events[0].model_copy(update={"event_id": name, "trigger": "single_agent"})
    store.append_many(view, [event("one"), event("two")], probe=True)
    store.append(view, event("three"), probe=True)
    stored = store.run(view.run_id)
    assert [e.seq for e in stored.events] == [1, 2, 3, 4]
    assert stored.usage == view.usage
    local.run_session(store, UserMessage(message="上海", request_version=view.request_version), view)
    with pytest.raises(StaleRun):
        store.append_many(view, [event("old")], probe=True)
    assert store.run(view.run_id) == stored


def test_bare_prices_and_caps_with_or_without_unit():
    for text in ("人均不超过80", "人均不要超过80元", "每人别超80", "人均不要高于80元", "每位不超80"):
        answer = ask("上海两人，" + text)
        assert not answer.missing_fields
        assert answer.data.max_avg_cost_cny == 80 and answer.data.target_avg_cost_cny is None
    assert ask("上海三人，总预算200，均摊").data.max_avg_cost_cny == 66.66
    assert ask("上海两人，预算200").missing_fields == ["budget"]
    assert ask("上海两人，人均80").data.target_avg_cost_cny == 80


def test_target_and_limit_stay_bound_to_their_numbers():
    for text in ("人均80元最多100元", "人均80元，上限100", "人均80，但不超过100元", "每人最多100元，最好80元"):
        answer = ask("上海两人，" + text)
        assert not answer.missing_fields
        assert (answer.data.target_avg_cost_cny, answer.data.max_avg_cost_cny) == (80, 100)
    assert "budget" in ask("上海两人，人均60到80").missing_fields
    assert "budget" in ask("上海两人，甲人均80，乙人均100").missing_fields
    assert "budget" in ask("上海两人，人均100元但最多80元").missing_fields
    assert ask("上海两人，人均80元距离不超过1公里").data.max_avg_cost_cny is None


def test_price_followup_does_not_read_dishes_as_currency():
    prior = ask("上海三人，甲乙都不吃火锅，人均80元，最多3道菜").data
    assert [m.restrictions for m in prior.members] == [["不吃火锅"], ["不吃火锅"], []]
    assert prior.target_avg_cost_cny == 80 and prior.max_avg_cost_cny is None
    updated = ask("上限100", prior).data
    assert (updated.target_avg_cost_cny, updated.max_avg_cost_cny) == (80, 100)
    assert ask("最多120", updated).data.max_avg_cost_cny == 120
    assert ask("最多2公里", updated).data.max_avg_cost_cny == 100
