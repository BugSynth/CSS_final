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
    assert updated.changed_fields == ["max_avg_cost_cny"] and updated.members == req.members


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
    assert ask("上海一共三个人，人均100元。").data.max_avg_cost_cny == 100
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
    assert ask("是人均", ambiguous.data).data.max_avg_cost_cny == 200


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
        monkeypatch.setattr(dsh, "run_agent", lambda *a, **kw: ("{}", []))
        assert client.post(URL+"dsh", json=body).status_code == 502

        def timeout(*args, **kwargs):
            raise TimeoutError("private debug message")

        monkeypatch.setattr(dsh, "run_agent", timeout)
        error = client.post(URL+"dsh", json=body)
        assert error.status_code == 504 and error.json()["detail"] == "model_timeout"
        assert client.get("/api/runs/parse-1/events").json()["next_seq"] == 1
