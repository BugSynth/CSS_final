"""Fixed adversarial turns. No provider or database."""
import pytest

from backend.tests.test_requirement_skills import answer
from backend.app.agents.requirement.parser import parse
from backend.app.schemas.api import AgentInput
from experiments.requirement_skills import BASE, CTX


def local(message, prior=None):
    return parse(AgentInput(context=CTX, message=message, request=prior))


@pytest.fixture
def prior():
    return local(BASE).data


@pytest.mark.parametrize("online", [False, True])
def test_split_after_resize(monkeypatch, online):
    state = local("上海两人，总预算301元，均摊").data
    for text, count, cap in [("改成三人", 3, 100.33), ("现在两人", 2, 150.5)]:
        out = answer(monkeypatch, state, text, []) if online else local(text, state)
        assert not out.missing_fields
        assert len(out.data.members) == count and out.data.max_avg_cost_cny == cap
        assert not any(m.preferences for m in out.data.members)
        state = out.data


@pytest.mark.parametrize("text", ["小李没有忌口", "小李不忌口", "小李对虾不过敏", "小李没有过敏史"])
def test_negation(monkeypatch, prior, text):
    for out in (local(text, prior), answer(monkeypatch, prior, text, [])):
        assert out.data.members == prior.members
        assert not out.missing_fields


@pytest.mark.parametrize("text", ["他不吃辣", "她不来了", "改为两人", "他喜欢烤肉", "小周对花生不过敏"])
def test_ambiguous(monkeypatch, prior, text):
    for out in (local(text, prior), answer(monkeypatch, prior, text, [])):
        assert out.data.members == prior.members
        assert out.next_actions == ["ask_user"]


@pytest.mark.parametrize("text,action,value", [
    ("小李喜欢安静", "forget", "安静"),
    ("小李不喜欢安静", "like", "安静"),
    ("小李喜欢安静，小王喜欢烤肉", "like", "烤肉"),
    ("小李对虾不过敏", "restrict", "虾过敏"),
    ("小李喜欢川菜", "dislike", "川菜"),
    ("小李喜欢安静", "like", "安静"),
])
def test_false_edit(monkeypatch, prior, text, action, value):
    op = dict(member="小李", quote=text, action=action, value=value)
    if text == "小李喜欢安静" and action == "like":
        op.update(weight=99)
    out = answer(monkeypatch, prior, text, [op])
    assert out.data.members == prior.members and out.missing_fields


@pytest.mark.parametrize("omitted", ["小王不来了", "小王取消火锅偏好", "小林也来"])
def test_partial_omission(monkeypatch, prior, omitted):
    text = "小李喜欢环境好"
    out = answer(monkeypatch, prior, omitted + "，" + text, [
        dict(member="小李", quote=text, action="like", value="环境好")])
    assert out.missing_fields and out.data.members == prior.members


def test_local_roster_and_followup(prior):
    out = local("小王不来了，小林也来，小林喜欢川菜", prior)
    assert {m.member_id for m in out.data.members} == {"小周", "小李", "小林"}
    assert not out.missing_fields
    assert not local("小林不来了", out.data).missing_fields


def test_conflict_resolution(monkeypatch, prior):
    out = answer(monkeypatch, prior, "必须火锅，小李不吃火锅", [])
    assert out.next_actions == ["ask_user"]
    done = answer(monkeypatch, out.data, "取消必选菜系", [])
    assert not done.missing_fields and done.data.members[1].restrictions == ["不吃火锅"]
