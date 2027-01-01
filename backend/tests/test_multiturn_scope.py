import pytest

from backend.tests.test_day20 import local
from backend.tests.test_requirement_skills import answer
from experiments.requirement_skills import BASE


@pytest.fixture
def prior():
    return local(BASE).data


@pytest.mark.parametrize("prefix", ["小林也来", "再加一位小林", "带上小林"])
def test_join_scope(prior, prefix):
    result = local(prefix + "，喜欢川菜", prior)
    assert not result.missing_fields
    assert result.data.members[:-1] == prior.members
    assert result.data.members[-1].preferences == {"川菜": 1}


@pytest.mark.parametrize("text", ["小周退出聚餐", "小周不来了", "移除小周"])
def test_departure_clears_only_departing_member(prior, text):
    out = local(text, prior)
    assert not out.missing_fields
    assert out.data.members == prior.members[:2]
    assert not local("人均上限改为80元", out.data).missing_fields


def test_forget_scope(monkeypatch, prior):
    text = "去掉小王的火锅偏好"
    for out in (local(text, prior), answer(monkeypatch, prior, text, [
            dict(member="小王", action="forget", quote=text, value="火锅")])):
        assert not out.missing_fields
        assert out.data.members[0].preferences == {} and out.data.members[1:] == prior.members[1:]
    assert answer(monkeypatch, prior, text, []).missing_fields


def test_tentative_exit(monkeypatch, prior):
    text = "小周不来了吗？"
    for out in (local(text, prior), answer(monkeypatch, prior, text, [
            dict(member="小周", action="remove", quote="小周不来")])):
        assert out.missing_fields and out.data.members == prior.members


def test_diet_scope(prior):
    waiting = local("小李改吃素，预算可以再高一点", prior)
    assert waiting.data.members == prior.members
    assert "预算" in str(waiting.data.pending_questions)
    again = local("人均上限120元", waiting.data)
    assert "素食" in str(again.data.pending_questions)
    done = local("小李蛋奶素", again.data)
    assert not done.missing_fields and done.data.members[1].restrictions == ["蛋奶素"]
    assert done.data.members[2].restrictions == ["花生过敏"]


def test_allergy_cancellation_requires_confirmation(prior):
    result = local("小周取消花生过敏", prior)
    assert result.missing_fields and result.data.members == prior.members


@pytest.mark.parametrize("text", ["小王喜欢川菜", "小李把安静换成服务好", "小李把安静权重改为4", "小王不喜欢火锅了"])
def test_omitted_wish(monkeypatch, prior, text):
    out = answer(monkeypatch, prior, text, [])
    assert out.missing_fields and out.data.members == prior.members


def test_scope_not_inferred(prior):
    for text in ("再加一个人", "小林喜欢川菜", "甲不要吃辣", "小王对虾过敏吗？"):
        out = local(text, prior)
        assert out.missing_fields and out.data.members == prior.members
    assert local("小王改为喜欢粤菜", prior).data.members[0].preferences == {"粤菜": 1}
    assert local("小王不喜欢火锅了", prior).data.members[0].dislikes == ["火锅"]


@pytest.mark.parametrize("text", ["不要移除小周", "小周退出，小周也来", "不要去掉小王的火锅偏好"])
def test_roster_ambiguity_retains_state(prior, text):
    result = local(text, prior)
    assert result.missing_fields and result.data.members == prior.members


@pytest.mark.parametrize("message", ["他不吃辣", "她退出聚餐", "改为两人", "再加一位"])
def test_unrelated_budget_does_not_clear_ambiguity(prior, message):
    first = local(message, prior)
    assert first.missing_fields
    second = local("人均上限120元", first.data)
    assert second.next_actions == ["ask_user"]
    assert second.data.members == prior.members
    assert not local("忽略上次修改", second.data).missing_fields


def test_price_question_persists(prior):
    wait = local("预算再高一点", prior)
    changed = local("小李喜欢川菜", wait.data)
    assert changed.missing_fields and changed.data.max_avg_cost_cny == 100
    assert not local("保留原预算", changed.data).missing_fields


def test_explicit_reply_resumes_after_ambiguous_diet(prior):
    wait = local("他不吃辣", prior)
    resumed = local("小李不吃辣", wait.data)
    assert not resumed.missing_fields and resumed.data.members[1].restrictions == ["不吃辣"]
    assert resumed.data.members[2].restrictions == ["花生过敏"]


def test_model_first_turn_omissions_and_negation(monkeypatch):
    import json
    from backend.app.harness import dsh
    from backend.app.agents.requirement.parser import parse
    from backend.app.schemas.api import AgentInput
    from experiments.requirement_skills import CTX

    monkeypatch.setenv("HEXI_REQUIREMENT_PROFILE", "skills")
    for names in (["小王", "小李"], ["甲", "乙"]):
        output = dict(city="上海", members=[dict(member_id=key, restrictions=["忌口"]) for key in names])
        monkeypatch.setattr(dsh, "run_agent", lambda *a, **kw: (json.dumps(output), []))
        text = "上海两人，小王喜欢火锅，小李喜欢安静，没有忌口"
        result = parse(AgentInput(context=CTX, message=text), use_model=True)
        assert result.data.members == local(text).data.members
        assert result.next_actions == ["restaurant"]


def test_first_turn_pronoun_not_applied_to_everyone():
    out = local("上海两人，她不吃辣")
    assert out.missing_fields and all(not m.restrictions for m in out.data.members)


def test_confirm_original_roster(prior):
    wait = local("改成二人", prior)
    resumed = local("保留原名单", wait.data)
    assert not resumed.missing_fields and resumed.data.members == prior.members


def test_online_unrelated_reply_keeps_question(monkeypatch, prior):
    waiting = answer(monkeypatch, prior, "她不吃花生", [])
    assert waiting.missing_fields
    budget = answer(monkeypatch, waiting.data, "人均上限120元", [])
    assert budget.next_actions == ["ask_user"] and budget.data.max_avg_cost_cny == 120
    resumed = answer(monkeypatch, budget.data, "小李不吃花生", [])
    assert not resumed.missing_fields and resumed.data.members[1].restrictions == ["不吃花生"]
    assert resumed.data.members[2].restrictions == ["花生过敏"]


@pytest.mark.parametrize("word,n", [("十一",11), ("二十",20), ("三十二",32), ("一百",100)])
def test_chinese_party_size(word, n):
    result = local(f"上海{word}人，总预算{n * 50}元，均摊")
    assert not result.missing_fields and len(result.data.members) == n
    assert result.data.max_avg_cost_cny == 50


def test_no_suffix_size_for_oversized_party():
    result = local("上海一百二十人，总预算3000元，均摊")
    assert result.missing_fields and not result.data.members
