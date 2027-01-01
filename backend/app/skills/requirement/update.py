"""Validated edits for one turn. A bad operation rejects the entire proposed edit set."""
import re
from typing import Literal

from pydantic import Field

from backend.app.schemas.contracts import Contract, GroupRequest, Member

FORMAT = """只输出 JSON，不要重写上轮需求。
{"operations":[{"action":"like","member":"小张","value":"安静","weight":2,"quote":"小张更喜欢安静"}],"questions":[]}
operations 只记录这轮明确变化，未变时为空数组。每条 quote 须逐字来自本轮，含成员名与依据。
action 只允许 add（加入）、remove（退出）、like（设置偏好及正权重，默认1）、dislike（不喜欢）、forget（删除一项软偏好）、restrict（新增限制）。
add、remove 只给 action、member、quote。其他动作另填 value，只有 like 可填 weight。
替换偏好分为 forget 和 like。禁止用 remove 撤销口味。未明确成员的修改请提问。
例“小林也来，喜欢川菜”先 add 再 like，两条均可引用整句。
城市、预算、距离、必选菜系由程序单独更新。questions 是待澄清问题的字符串数组。
"""


class Edit(Contract):
    action: Literal["add", "remove", "like", "dislike", "forget", "restrict"]
    member: str = Field(min_length=1, max_length=64)
    quote: str = Field(min_length=1, max_length=512)
    value: str | None = Field(default=None, min_length=1, max_length=80)
    weight: float | None = Field(default=None, gt=0)


class Update(Contract):
    operations: list[Edit] = Field(max_length=128)
    questions: list[str] = Field(default_factory=list, max_length=8)


def apply_update(prior: GroupRequest, text: str, update: Update) -> list[Member]:
    people = {p.member_id: p.model_copy(deep=True) for p in prior.members}
    roster = set()
    for edit in update.operations:
        who, action, value = edit.member, edit.action, edit.value
        if edit.quote not in text or who not in edit.quote:
            raise ValueError("unconfirmed_member")
        if action != "like" and edit.weight is not None:
            raise ValueError("unexpected_weight")
        if action in ("add", "remove"):
            if who in roster or value is not None:
                raise ValueError("ambiguous_roster")
            roster.add(who)
            name = re.escape(who)
            if action == "remove":
                leave = (name + r"(?:今天|这次|临时|今晚|明天)?(?:不来|不去|不参加|不吃了|退出|来不了)"
                         + r"|(?:移除|去掉|删除)" + name + r"(?=$|[，,。；;！!\s])")
                if (who not in people or not re.search(leave, edit.quote) or not re.search(leave, text)
                        or re.search(r"(?:不要|别|不能|不想|不)(?:移除|去掉|删除)" + name, text)):
                    raise ValueError("unconfirmed_exit")
                del people[who]
            else:
                join = (r"(?:加入|新增|再加|带上|加上)(?:一位|一个)?" + name
                        + r"|" + name + r"(?:也来|也去|参加|加入|一起[来去])")
                if who in people or not re.search(join, edit.quote) or re.search(r"^(?:他|她|那位|一位|一个人)$", who):
                    raise ValueError("unconfirmed_add")
                people[who] = Member(member_id=who)
            continue
        if not value or who not in people:
            raise ValueError("unknown_preference_owner")
        person = people[who]
        # Scope the quoted value to its owner. Reject direction changes and implicit weights.
        scope = edit.quote.split(who, 1)[1]
        others = [re.escape(key) for key in people if key != who]
        if others:
            scope = re.split("|".join(others), scope, maxsplit=1)[0]
        if action == "forget" and re.search(r"(?:取消|撤销|删除|去掉)" + re.escape(who + "的" + value + "偏好"), edit.quote):
            scope = "取消" + value
        if action == "restrict" and re.search("不过敏|没有过敏|不忌口|没有忌口", scope):
            raise ValueError("negated_restriction")
        if action != "restrict":
            if value not in scope:
                raise ValueError("wrong_owner")
            before = scope.split(value, 1)[0]
            negative = re.search("不太喜欢|不喜欢|讨厌|不想吃", before)
            if action == "dislike" and not negative:
                raise ValueError("unsigned_dislike")
            if action == "forget" and not re.search("取消|删除|去掉|撤销|不再喜欢|换成|改为|改成", scope):
                raise ValueError("unsigned_forget")
            if action == "like":
                if negative or re.search("不再喜欢|取消|去掉|删除", before) or not re.search(
                        "喜欢|偏好|爱吃|想吃|换成|改成|改为|权重", scope):
                    raise ValueError("unsigned_like")
                if edit.weight and edit.weight != 1:
                    number = re.search(r"权重[^\d，,。；;]{0,5}(\d+(?:\.\d+)?)", scope)
                    implied = 3 if re.search("最喜欢|非常喜欢", before) else 2 if "更喜欢" in before else 1
                    if edit.weight != (float(number[1]) if number else implied):
                        raise ValueError("unsupported_weight")
        if action == "restrict":
            item = value.removeprefix("不吃").removesuffix("过敏")
            if value.endswith("过敏") and "过敏" not in edit.quote:
                raise ValueError("unconfirmed_allergy")
            if not item or item not in scope or not re.search("过敏|忌|不吃|不能吃|素食|吃素|纯素|蛋奶素|禁食|清真", scope):
                raise ValueError("unconfirmed_restriction")
            if value not in person.restrictions:
                person.restrictions.append(value)
            continue
        if value not in edit.quote:
            raise ValueError("unconfirmed_wish")
        if action == "forget" and value not in person.preferences and value not in person.dislikes:
            raise ValueError("unknown_wish")
        person.preferences.pop(value, None)
        person.dislikes = [p for p in person.dislikes if p != value]
        if action == "like":
            person.preferences[value] = edit.weight or 1
        elif action == "dislike":
            person.dislikes.append(value)
    if not 1 <= len(people) <= 100:
        raise ValueError("invalid_roster")
    return [Member.model_validate(p.model_dump()) for p in people.values()]


def check_coverage(prior, text, proposed, local):
    """Fail closed on explicit changes missing from a partially correct model batch."""
    original = {m.member_id: m for m in prior.members}
    actual = {m.member_id: m for m in proposed}
    expected = {m.member_id: m for m in local}
    if expected.keys() != actual.keys():
        raise ValueError("missed_roster")
    for key, member in expected.items():
        if key not in text or key not in actual:
            continue
        before = original.get(key, Member(member_id=key))
        after = actual[key]
        for wish in set(before.preferences) | set(before.dislikes) | set(member.preferences) | set(member.dislikes):
            if wish not in text and wish not in before.preferences and wish not in before.dislikes:
                continue
            old = before.preferences.get(wish), wish in before.dislikes
            want = member.preferences.get(wish), wish in member.dislikes
            got = after.preferences.get(wish), wish in after.dislikes
            if old != want and got != want:
                raise ValueError("missed_wish")
