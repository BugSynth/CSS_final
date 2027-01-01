from types import SimpleNamespace

import pytest

from backend.app.harness.business import bound_receipts
from backend.app.skills.business import NAMES, instruction, select
from backend.app.schemas.contracts import Member
from backend.app.services.reviews import review_signals
from backend.tests.harness.test_verification_recovery import frames_for


def test_selective_guides(monkeypatch):
    monkeypatch.setenv("HEXI_BUSINESS_PROFILE", "skills")
    req = SimpleNamespace(members=[Member(member_id="甲")])
    assert select("restaurant", req) == ("snapshot-search",)
    assert select("recommendation", req) == ("grounded-decision",)
    req.members.append(Member(member_id="乙", dislikes=["安静"], restrictions=["花生过敏"]))
    assert select("restaurant", req) == ("snapshot-search", "review-counterexamples", "dietary-uncertainty")
    assert select("recommendation", req) == ("grounded-decision", "group-tradeoff", "dietary-uncertainty")
    assert select("verification", req) == ("independent-audit", "dietary-uncertainty")
    for name in NAMES:
        assert instruction(name).startswith("[" + name + "]")
    with pytest.raises(ValueError):
        instruction("../requirement")
    monkeypatch.setenv("HEXI_BUSINESS_PROFILE", "legacy")
    assert not select("restaurant", req)


@pytest.mark.parametrize("field,bad", [("arguments", '{"fake":1}'), ("step", 42), ("callId", "other")])
def test_bound_score(field, bad):
    summary = {"ranked": 2, "citations": 3}
    turn = SimpleNamespace(tools=["score_restaurants"], summaries=[summary])
    frames = frames_for(summary)
    call = frames[1]["data"]
    call["name"] = turn.tools[0]
    assert bound_receipts(turn, frames)
    call[field] = bad
    assert not bound_receipts(turn, frames)


def test_review_direction():
    assert review_signals("环境好，午间安静，但是晚上非常吵", {"安静"}) == {"安静": "mixed"}
    assert review_signals("不太安静", {"安静"}) == {"安静": "negative"}
    assert review_signals("不是很安静", {"安静"}) == {}
