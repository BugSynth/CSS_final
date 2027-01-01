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
