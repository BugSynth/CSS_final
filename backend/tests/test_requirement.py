import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.app.agents.requirement.parser import parse
from backend.app.harness import dsh
from backend.app.main import create_app
from backend.app.schemas.api import AgentInput

SAMPLE = json.loads((Path(__file__).parent / "fixtures/day3.json").read_text(encoding="utf8"))
MESSAGES = SAMPLE["messages"]
CTX = SAMPLE["context"]
URL = "/api/agents/requirement/runs?mode="


def ask(message, prior=None, **kwargs):
    return parse(AgentInput(context=CTX, message=message, request=prior, **kwargs))


def test_group_preferences_and_restrictions():
    result = ask(MESSAGES["normal"])
    assert result.next_actions == ["restaurant"]
    req = result.data
    assert req.city == "上海" and req.max_avg_cost_cny == 80
    a, b, c = req.members
    assert a.preferences == {"本帮菜": 1} and b.preferences == {"安静": 1}
    assert c.restrictions == ["花生过敏"]
    assert not req.required_cuisines
    assert ask(MESSAGES["hard"]).data.required_cuisines == ["火锅"]
    updated = ask("人均改成120元", req).data
    assert updated.changed_fields == ["target_avg_cost_cny", "max_avg_cost_cny"]
    assert updated.members == req.members and updated.target_avg_cost_cny == 120
    assert updated.max_avg_cost_cny is None


@pytest.mark.parametrize("message, field", [
    ("上海三人，总预算300元，是否均摊？", "budget"),
    ("上海三人，总预算300元，不均摊", "budget"),
    ("上海两个人，人均八十元", "budget"),
    ("北京两人，距离500以内", "max_distance_m"),
    ("在成都吃饭，总预算300元，均摊", "members"),
])
def test_does_not_guess_constraints(message, field):
    result = ask(message)
    assert field in result.missing_fields and result.next_actions == ["ask_user"]
    assert result.data.max_avg_cost_cny is None


def test_budget_requires_confirmation_and_party_size():
    assert ask("上海一共三个人，人均100元。").data.target_avg_cost_cny == 100
    assert ask("成都三人均摊，总预算300元。").data.max_avg_cost_cny == 100
    assert ask("上海一共三个人，预算300元。").missing_fields == ["budget"]
    first = ask(MESSAGES["budget"])
    assert first.missing_fields == ["budget"] and first.data.max_avg_cost_cny is None
    assert ask("不均摊", first.data).next_actions == ["ask_user"]
    second = ask(MESSAGES["split"], first.data)
    assert second.next_actions == ["restaurant"] and second.data.max_avg_cost_cny == 100
    assert ask("北京三人，总预算200元，均摊").data.max_avg_cost_cny == 66.66
    unknown = ask("总预算200元，均摊")
    assert {"city", "members", "budget"} <= set(unknown.missing_fields)
    assert ask("上海，两个人", unknown.data).data.max_avg_cost_cny == 100
    ambiguous = ask(MESSAGES["ambiguous"])
    assert not ambiguous.data.required_cuisines
    assert ambiguous.missing_fields == ["budget"]
    assert ask("是人均", ambiguous.data).data.target_avg_cost_cny == 200


def test_origin_must_be_same_grid():
    waiting = ask(MESSAGES["distance"])
    assert waiting.data.max_distance_m == 1500 and waiting.missing_fields == ["origin"]
    for key in ("unknown_origin", "origin"):
        assert ask("从这里出发", waiting.data, origin=SAMPLE[key]).data.origin is None
    valid = {**SAMPLE["origin"], "coordinate_system": CTX["snapshot_id"]}
    final = ask("使用同源坐标", waiting.data, origin=valid)
    assert final.data.origin and final.next_actions == ["restaurant"]
    assert final.data.changed_fields == ["origin"]


def test_local_api_and_real_time_followup():
    with TestClient(create_app()) as client:
        payload = {"context": CTX, "message": "上海二人聚餐，现在营业的店"}
        first = client.post(URL+"local", json=payload)
        assert first.headers["X-Snapshot-Id"] == CTX["snapshot_id"]
        assert first.json()["missing_fields"] == ["realtime"]
        second = client.post(URL+"local", json={**payload, "message": "只看历史",
                             "request": first.json()["data"]})
        assert second.json()["next_actions"] == ["restaurant"]
        page = client.get("/api/runs/parse-1/events?after_seq=1")
        assert page.headers["X-Snapshot-Id"] == CTX["snapshot_id"]
        assert [e["seq"] for e in page.json()["events"]] == [2]


def test_dsh_uses_validated_output_and_handles_errors(monkeypatch):
    monkeypatch.delenv("ENABLE_DSH", raising=False)
    body = {"context": CTX, "message": "成都两人，总预算200元"}
    with TestClient(create_app()) as client:
        assert client.post(URL+"dsh", json=body).status_code == 503
        monkeypatch.setenv("ENABLE_DSH", "1")

        def model(role, prompt, timeout):
            assert role == "requirement" and timeout == 55 and body["message"] in prompt
            return json.dumps(dict(city="成都", members=[dict(member_id="甲"), dict(member_id="乙")])), []

        monkeypatch.setattr(dsh, "run_agent", model)
        result = client.post(URL+"dsh", json=body).json()
        assert result["missing_fields"] == ["budget"]
        assert result["usage"]["role"] == "requirement"
        assert result["usage"]["skills"] == ["intent-understanding", "member-management"]
        assert result["usage"]["model_calls"] is None
        monkeypatch.setattr(dsh, "run_agent", lambda *a, **kw: ("{}", []))
        assert client.post(URL+"dsh", json=body).status_code == 502

        def timeout(*args, **kwargs):
            raise TimeoutError("private debug message")

        monkeypatch.setattr(dsh, "run_agent", timeout)
        error = client.post(URL+"dsh", json=body)
        assert error.status_code == 504 and error.json()["detail"] == "model_timeout"
        assert error.json()["usage"]["input_tokens"] is None
        assert error.json()["usage"]["elapsed_ms"] >= 0
        assert "private debug" not in error.text
        assert client.get("/api/runs/parse-1/events").json()["next_seq"] == 1


def test_target_and_cap_are_independent():
    target = ask("上海两人，人均80元，距离500米以内")
    assert target.data.target_avg_cost_cny == 80 and target.data.max_avg_cost_cny is None
    cap = ask("上海两人，人均不超过80元").data
    assert cap.target_avg_cost_cny is None and cap.max_avg_cost_cny == 80
    both = ask("上海两人，人均80元左右，最多100元").data
    assert (both.target_avg_cost_cny, both.max_avg_cost_cny) == (80, 100)
    assert ask("人均上限70元", both).missing_fields == ["budget"]
    assert ask("预算不限", both).data.target_avg_cost_cny is None
    assert ask("成都两人，甲人均80元，乙人均120元").missing_fields == ["budget"]


def test_weighted_dislikes_and_revisions():
    req = ask("上海两人，甲更喜欢火锅，喜欢安静，乙不喜欢火锅，乙喜欢川菜权重4，乙花生过敏").data
    a, b = req.members
    assert a.preferences == {"火锅": 2, "安静": 1}
    assert b.preferences == {"川菜": 4} and b.dislikes == ["火锅"]
    assert b.restrictions == ["花生过敏"] and req.preference_conflicts
    next_req = ask("甲取消火锅，乙改吃粤菜", req).data
    assert next_req.members[0].preferences == {"安静": 1}
    assert next_req.members[1].preferences == {"粤菜": 1}
    assert next_req.members[1].restrictions == ["花生过敏"]
    assert not next_req.preference_conflicts
    assert next_req.changed_fields == ["members"]
    assert req.members[0].preferences["火锅"] == 2


def test_alternatives_and_blocking_conflicts():
    req = ask("成都两人，只考虑火锅或川菜").data
    assert req.required_cuisines == ["火锅", "川菜"]
    assert ask("不限菜系", req).data.required_cuisines == []
    blocked = ask("成都两人，甲必须吃火锅，乙必须吃川菜")
    assert blocked.next_actions == ["ask_user"]
    assert ask("人均80元", blocked.data).next_actions == ["ask_user"]
    assert ask("只考虑川菜", blocked.data).next_actions == ["restaurant"]
    assert ask("上海两人，必须吃火锅，乙不吃火锅").next_actions == ["ask_user"]


def test_http_target_and_model_negation(monkeypatch):
    monkeypatch.setenv("ENABLE_DSH", "1")
    raw = json.dumps({"city": "上海", "members": [{"member_id": "甲", "preferences": {"火锅": 1}}]})
    monkeypatch.setattr(dsh, "run_agent", lambda *a, **kw: (raw, []))
    with TestClient(create_app()) as client:
        body = {"context": CTX, "message": "上海一人，甲不喜欢火锅，人均80元"}
        for mode in ("local", "dsh"):
            data = client.post(URL + mode, json=body).json()["data"]
            assert data["target_avg_cost_cny"] == 80 and data["max_avg_cost_cny"] is None
            assert data["members"][0]["dislikes"] == ["火锅"]
            assert not data["members"][0]["preferences"]


def test_distance_and_budget_edits_stay_independent():
    req = ask(MESSAGES["target"]).data
    assert req.target_avg_cost_cny == 80 and req.max_avg_cost_cny is None
    one = ask("距离500米以内", req).data
    assert one.max_avg_cost_cny is None and one.target_avg_cost_cny == 80
    two = ask("最多100元", one).data
    assert two.max_avg_cost_cny == 100 and two.target_avg_cost_cny == 80
    three = ask("人均上限改成110元", two).data
    assert three.max_avg_cost_cny == 110 and three.target_avg_cost_cny == 80
    assert ask("取消上限", three).data.max_avg_cost_cny is None
    assert ask("上海两人，人均80元距离500米以内").data.max_avg_cost_cny is None
    assert "budget" in ask("上海两人，人均60到80元").missing_fields


def test_named_replacement_preserves_others_and_opposing_tastes():
    first = ask("上海两人，甲喜欢辣和安静，乙喜欢清淡和安静").data
    assert first.preference_conflicts == ["甲喜欢辣，乙喜欢清淡"]
    second = ask("甲把辣换成川菜，乙把安静的权重改为3", first).data
    assert second.members[0].preferences == {"川菜": 1, "安静": 1}
    assert second.members[1].preferences == {"清淡": 1, "安静": 3}
    assert not second.preference_conflicts
    assert ask("人均80元", second).data.members == second.members


def test_dsh_merges_cuisine_restriction_once(monkeypatch):
    from backend.app.agents.requirement import parser
    details = parser.Details(city="上海", members=[
        parser.Member(member_id="甲", restrictions=["花生过敏"]),
        parser.Member(member_id="乙", restrictions=["火锅"])])
    monkeypatch.setattr(parser, "call_model", lambda *args, **kwargs: details)
    msg = "上海两人聚餐，甲花生过敏，乙不吃火锅，人均最多120元。"
    result = parse(AgentInput(context=CTX, message=msg), use_model=True)
    assert [m.restrictions for m in result.data.members] == [["花生过敏"], ["不吃火锅"]]


@pytest.mark.parametrize("cancel", ["取消距离限制", "不限制距离", "距离不限"])
def test_cancel_distance_from_workbench(cancel):
    waiting = ask("上海两人，甲喜欢川菜，乙喜欢环境好，人均最多100元，距离3公里以内")
    assert waiting.missing_fields == ["origin"]
    resumed = ask(cancel, waiting.data)
    assert resumed.data.max_distance_m is None and resumed.data.max_avg_cost_cny == 100
    assert resumed.next_actions == ["restaurant"]
    assert ask(cancel, ask("北京两人，距离500以内").data).data.pending_questions == []


@pytest.mark.parametrize("message", ["无人过敏", "没有忌口", "没有人过敏"])
def test_negative_dietary_statement(message):
    plain = ask("上海两人，甲喜欢火锅，乙喜欢川菜，" + message)
    assert not any(m.restrictions for m in plain.data.members)
    assert "restrictions" not in plain.missing_fields
    prior = ask("上海两人，甲花生过敏，乙喜欢川菜")
    assert ask(message, prior.data).data.members[0].restrictions == ["花生过敏"]


@pytest.mark.parametrize("actual,wish", [("日本料理", "日料"), ("日料", "日本料理")])
def test_cuisine_aliases(actual, wish):
    from types import SimpleNamespace
    from backend.app.services.constraints import constraints
    from backend.app.orchestration.criteria import exclusive

    req = ask(f"上海两人，甲不吃{wish}，乙喜欢{actual}，必须吃{actual}")
    assert "cuisines" in req.missing_fields
    shop = SimpleNamespace(city="上海", cuisine=actual, avg_cost_cny=50, distance_m=None)
    checks = constraints(req.data, shop)
    assert checks["required_cuisines"] == "PASS"
    assert checks[f"restrictions/甲/不吃{wish}"] == "FAIL"
    assert not exclusive(ask(f"上海两人，甲喜欢{wish}，乙喜欢{actual}").data)
