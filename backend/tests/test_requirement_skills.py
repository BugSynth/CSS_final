import json

import pytest

from backend.app.agents.requirement.parser import parse
from backend.app.harness import dsh
from backend.app.harness.llm import ModelError
from backend.app.schemas.api import AgentInput
from backend.app.skills.requirement import NAMES, instruction, select
from experiments.requirement_skills import BASE, CASES, CTX, assess


@pytest.fixture
def prior():
    return parse(AgentInput(context=CTX, message=BASE)).data


def answer(monkeypatch, prior, text, operations, questions=()):
    monkeypatch.setenv("HEXI_REQUIREMENT_PROFILE", "skills")
    def model(role, prompt, **kwargs):
        assert role == "requirement"
        assert BASE not in prompt
        assert "[conversation-update]" in prompt
        return json.dumps(dict(operations=operations, questions=questions)), []
    monkeypatch.setattr(dsh, "run_agent", model)
    return parse(AgentInput(context=CTX, message=text, request=prior), use_model=True)


def test_skill_routing(prior):
    assert select(BASE, None) == (NAMES[0], NAMES[2], NAMES[3])
    assert select("预算调整", prior) == NAMES
    assert select("北京两人", None) == (NAMES[0], NAMES[2])
    for name in NAMES:
        assert instruction(name).startswith("[" + name + "]")
    with pytest.raises(ValueError):
        instruction("../parser")


def test_named_change_is_scoped(monkeypatch, prior):
    before = prior.model_dump()
    updated = answer(monkeypatch, prior, CASES["roster"], [
        dict(action="remove", member="小王", quote="小王今天不来了"),
        dict(action="add", member="小林", quote="小林也来"),
        dict(action="like", member="小林", value="川菜", quote="小林喜欢川菜"),
    ])
    assert all(assess("roster", updated).values())
    assert updated.data.changed_fields == ["members"]
    assert prior.model_dump() == before


def test_replacement_and_soft_deletion(monkeypatch, prior):
    quote = "小李把安静换成环境好"
    updated = answer(monkeypatch, prior, CASES["preference"], [
        dict(action="forget", member="小李", value="安静", quote=quote),
        dict(action="like", member="小李", value="环境好", quote=quote),
        dict(action="forget", member="小王", value="火锅", quote="小王不再喜欢火锅"),
    ])
    assert all(assess("preference", updated).values())


def test_clarifications_keep_limits(monkeypatch, prior):
    updated = answer(monkeypatch, prior, CASES["clarify"], [], ["吃素能接受蛋奶吗？", "预算上限是多少？"])
    assert all(assess("clarify", updated).values())


def test_ungrounded_batch_does_not_change_roster(monkeypatch, prior):
    updated = answer(monkeypatch, prior, "小王今天不来了，小李喜欢火锅", [
        dict(action="remove", member="小王", quote="小王今天不来了"),
        dict(action="like", member="小李", value="川菜", quote="小李喜欢火锅"),
    ])
    assert updated.data.members == prior.members
    assert updated.next_actions == ["ask_user"]


def test_member_count_and_shared_budget(monkeypatch):
    first = parse(AgentInput(context=CTX, message="上海两人，小王喜欢安静，小李喜欢火锅，总预算300元，均摊")).data
    result = answer(monkeypatch, first, "小周也来", [dict(action="add", member="小周", quote="小周也来")])
    assert result.data.max_avg_cost_cny == 100 and not result.missing_fields
    later = answer(monkeypatch, result.data, "小周喜欢川菜", [
        dict(action="like", member="小周", value="川菜", quote="小周喜欢川菜")])
    assert len(later.data.members) == 3 and not later.missing_fields


def test_invalid_operation_cannot_remove_restrictions(monkeypatch, prior):
    with pytest.raises(ModelError, match="invalid_model_response"):
        answer(monkeypatch, prior, "小周没事", [dict(action="unrestrict", member="小周", quote="小周没事")])
    assert prior.members[-1].restrictions == ["花生过敏"]


def test_baselines_still_use_full_details(monkeypatch, prior):
    for mode in ("legacy", "prompt"):
        monkeypatch.setenv("HEXI_REQUIREMENT_PROFILE", mode)
        def model(role, prompt, **kwargs):
            assert ("[intent-understanding]" in prompt) == (mode == "prompt")
            return json.dumps(dict(city="上海", members=[m.model_dump() for m in prior.members])), []
        monkeypatch.setattr(dsh, "run_agent", model)
        result = parse(AgentInput(context=CTX, message="人均最多90元", request=prior), use_model=True)
        assert result.data.members == prior.members and result.data.max_avg_cost_cny == 90


def test_cancelling_wish_cannot_delete_diner(monkeypatch, prior):
    text = "去掉小王的火锅偏好"
    out = answer(monkeypatch, prior, text, [dict(action="remove", member="小王", quote=text)])
    assert out.data.members == prior.members and out.next_actions == ["ask_user"]


def test_no_silent_roster_loss(monkeypatch, prior):
    out = answer(monkeypatch, prior, "小周不来了", [])
    assert out.data.members == prior.members and out.next_actions == ["ask_user"]


def test_restriction_carried_if_model_omits_it(monkeypatch, prior):
    out = answer(monkeypatch, prior, "小李不吃火锅", [])
    assert out.data.members[1].restrictions == ["不吃火锅"]
    assert out.data.members[2].restrictions == ["花生过敏"]
