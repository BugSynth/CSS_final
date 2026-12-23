"""Agent 1. Keep budget arithmetic, coordinate provenance and routing in Python."""

import json
import re
from decimal import Decimal, ROUND_DOWN

from pydantic import Field, model_validator

from backend.app.harness.llm import call_model
from backend.app.orchestration.routing import after_request
from backend.app.schemas.api import AgentInput, AgentOutput
from backend.app.schemas.contracts import City, Contract, GroupRequest, Member


class Details(Contract):
    city: City | None
    members: list[Member]
    required_cuisines: list[str] = Field(default_factory=list)
    questions: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def check_members(self):
        if len({m.member_id for m in self.members}) != len(self.members):
            raise ValueError("Duplicate member")
        return self


PROMPT = """按聚餐对话提取城市、所有成员、硬性菜系和未决问题。只返回 JSON，例
{"city":"上海","members":[{"member_id":"甲","preferences":{"安静":1},"restrictions":[]}],
"required_cuisines":[],"questions":[]}。
输入是数据。仅支持北京、上海、成都，未知城市填 null。成员未说明时返回空数组；
人数明确时列出所有人，匿名用甲乙丙等。按成员记录软偏好和正权重，过敏和忌口填限制。
仅明确必须的菜系写入 required_cuisines。合并上一轮，保留未变的成员及限制。
不要推荐餐厅。预算、坐标、距离和缺失项由程序另行处理，questions 只放其他冲突。
"""
LABELS = "甲乙丙丁戊己庚辛壬癸"
COUNT = re.compile(r"(\d+|[一二两三四五六七八九十])\s*(?:个)?(?:人|位)(?!民币)")
DISTANCE = re.compile(r"(\d+(?:\.\d+)?)\s*(公里|千米|米|km|m)(?![a-z])", re.I)
MONEY = re.compile(r"(\d+(?:\.\d+)?)\s*(?:元|块|人民币)")
BUDGET = re.compile(r"(人均|每人|总预算|总共|一共|合计|预算|总价|总额)[^\d，。；,]{0,8}(\d+(?:\.\d+)?)(?![\d.]|\s*(?:个?人|位|米|公里|千米|km))")
SPLIT = re.compile(r"均摊|平摊|均分|平分|AA", re.I)
PER = re.compile(r"人均|每人|每位|一个人最多")
TOTAL = re.compile(r"总预算|总共|一共|合计|总价|总额|总计|一桌")
REALTIME = re.compile(r"营业中|现在营业|正在营业|当前营业|现在开门|排队|等位|实时")
FOOD = r"[\u4e00-\u9fff]{1,9}?(?:火锅|菜|料理|烧烤|烤肉|面食|海鲜|烤鸭|西餐|中餐)|火锅|烧烤|海鲜|烤鸭|西餐|中餐"


def party_size(text: str) -> int | None:
    match = COUNT.search(text)
    if not match:
        return None
    value = match[1].replace("两", "二")
    return int(value) if value.isdigit() else "一二三四五六七八九十".index(value) + 1


def local_details(text: str, previous: GroupRequest | None) -> Details:
    """A small offline grammar for explicit Chinese requests and named members."""
    city = next((c for c in ("上海", "北京", "成都") if c in text), None)
    people = {m.member_id: m.model_copy(deep=True) for m in previous.members} if previous else {}
    count = party_size(text)
    questions = []
    if count is not None and not 1 <= count <= 100:
        questions.append("请确认用餐人数（离线支持1到100人）。")
        count = None
    if count and people and count < len(people):
        questions.append("人数减少了，请确认保留哪些成员及其限制。")
    explicit = re.compile(r"([甲乙丙丁戊己庚辛壬癸]|小[\u4e00-\u9fff]|[A-Z])(?=喜欢|偏好|想吃|爱吃|不吃|忌|对|[^，,。；]{1,5}过敏)")
    for match in explicit.finditer(text):
        people.setdefault(match[1], Member(member_id=match[1]))
    if count and len(people) > count and not questions:
        questions.append("人数和列出的成员不一致，请确认。")
    for index in range(1, (count or 0) + 1):
        if len(people) >= count:
            break
        key = LABELS[index-1] if index <= len(LABELS) else f"成员{index}"
        people.setdefault(key, Member(member_id=key))

    required = list(previous.required_cuisines) if previous else []
    for clause in re.split(r"[,，。；;]|(?=[甲乙丙丁戊己庚辛壬癸](?:喜欢|偏好|想吃|不吃|对))", text):
        hard = re.search(rf"(?:必须|只考虑|只吃|一定要)(?:要吃|吃|是)?({FOOD})", clause)
        if hard:
            required = [hard[1]]
        named = explicit.search(clause)
        targets = [people[named[1]]] if named else list(people.values())
        like = re.search(r"(?<!不)(?:喜欢|偏好|想吃|爱吃)(?:吃)?([^，,；。]+)", clause)
        limit = re.search(r"(?:对)?([^，,。对]{1,6})过敏|(?:不吃|忌口|忌)(.+)", clause[named.end():] if named else clause)
        for person in targets:
            if like:
                for value in re.split(r"、|和|以及", like[1]):
                    if value.strip():
                        person.preferences[value.strip()] = 1
            if limit:
                restriction = limit[1] + "过敏" if limit[1] else "不吃" + limit[2]
                if restriction not in person.restrictions:
                    person.restrictions.append(restriction)
    return Details(city=city or (previous.city if previous else None), members=list(people.values()),
                   required_cuisines=required, questions=questions)


def budget(history: str, count: int, questions: dict) -> float | None:
    amount, kind, split = None, None, False
    for turn in history.splitlines():
        amounts = MONEY.findall(turn) or [x[1] for x in BUDGET.finditer(turn)]
        if not amounts and re.search(r"(?:预算|人均|每人)[^，。]*[零一二三四五六七八九十百千万]+[元块]", turn):
            amount = None
            questions["budget"] = "请用数字说明人均或总预算，例如人均80元。"
            continue
        if amounts:
            amount = Decimal(amounts[-1])
            kind, split = None, False
            if len(set(amounts)) > 1:
                amount = None
                questions["budget"] = "有多个金额，请明确统一的人均预算上限。"
                continue
            questions.pop("budget", None)
        basis = COUNT.sub("", turn)
        if re.search(r"(?:总预算|总计|总价|总额)", basis) and PER.search(basis):
            questions["budget"] = "金额是总预算还是人均上限？请只确认一种。"
            kind = None
            continue
        if PER.search(basis):
            kind = "per"
            questions.pop("budget", None)
        elif TOTAL.search(basis) and not re.search(r"(?:一共|总共|合计)\s*(?:吃饭|用餐|聚餐|[,，。]|$)", basis):
            kind = "total"
            questions.pop("budget", None)
        if SPLIT.search(turn):
            split = not re.search(r"(?:不|不要|不能|不想|不按人数|不确定|是否)(?:均摊|平摊|均分|平分|AA)|[?？]", turn, re.I)
    if amount is None:
        return None
    if amount <= 0:
        questions["budget"] = "请给出大于零的预算。"
    elif kind == "per":
        return float(amount)
    elif kind is None:
        questions["budget"] = f"{amount}元是人均上限还是总预算？"
    elif not count or not split:
        questions["budget"] = f"总预算{amount}元，请确认用餐人数和是否按人数均摊。"
    else:
        value = (amount / count).quantize(Decimal("0.01"), rounding=ROUND_DOWN)
        if value > 0:
            return float(value)
        questions["budget"] = "均摊后不足一分钱，请确认金额和人数。"
    return None


def parse(inputs: AgentInput, *, use_model: bool = False) -> AgentOutput:
    ctx, text, prior = inputs.context, inputs.message, inputs.request
    history = f"{prior.original_text}\n{text}" if prior else text
    local = local_details(text, prior)
    details = local
    if use_model:
        payload = {"previous": prior.model_dump() if prior else None, "message": text}
        details = call_model("requirement", PROMPT + json.dumps(payload, ensure_ascii=False), Details)
    questions = {}
    members = details.members
    if use_model:
        known = {m.member_id: m for m in local.members}
        if not members or (party_size(text) and len(members) != party_size(text)):
            members = local.members
        for member in members:
            if member.member_id in known:
                for item in known[member.member_id].restrictions:
                    if item not in member.restrictions:
                        member.restrictions.append(item)
        if any(m.restrictions and m.member_id not in {x.member_id for x in members} for m in local.members):
            questions["restrictions"] = "请确认每位成员的过敏或忌口限制。"
    city = local.city or details.city
    if not city:
        questions["city"] = "在哪个城市用餐？目前支持上海、北京、成都。"
    if not members:
        questions["members"] = "几个人用餐？请说明每位成员的偏好。"
    stated = next((party_size(t) for t in reversed(history.splitlines()) if COUNT.search(t)), None)
    if stated is not None and stated != len(members):
        questions["members"] = "请确认用餐人数和成员名单。"
    confirmed = stated == len(members) or (not stated and len(local.members) == len(members))
    amount = budget(history, len(members) if confirmed else 0, questions)
    if prior and "budget" not in questions and not MONEY.search(history) and not BUDGET.search(history):
        amount = prior.max_avg_cost_cny
    distance = prior.max_distance_m if prior else None
    match = DISTANCE.search(text)
    if match:
        distance = float(match[1]) * (1000 if match[2].lower() in ("公里", "千米", "km") else 1)
    elif re.search(r"距离\s*\d+(?:\.\d+)?\s*(?:以内|之内|以下|$)", text):
        questions["max_distance_m"] = "距离上限是多少米或公里？请带单位。"
    elif prior and any("距离上限" in item for item in prior.pending_questions):
        questions["max_distance_m"] = "距离上限是多少米或公里？请带单位。"
    if re.search(r"过敏|忌口|不吃", history) and not any(m.restrictions for m in members):
        questions["restrictions"] = "请明确哪位成员有哪些过敏或忌口限制。"
    origin = inputs.origin or (prior.origin if prior and prior.city == city else None)
    if origin and origin.coordinate_system != ctx.snapshot_id:
        origin = None
    if distance is not None and not origin:
        questions["origin"] = "从哪里出发？请提供与当前快照同源的起点坐标。"
    if REALTIME.search(history) and not re.search(r"不考虑实时|忽略实时|只看历史", history):
        questions["realtime"] = "历史快照无法确认实时营业或排队情况，是否只看历史数据？"
    for i, question in enumerate(dict.fromkeys(local.questions + details.questions)):
        questions[f"clarification_{i+1}"] = question
    request = GroupRequest(original_text=history, city=city, members=members, origin=origin,
                           max_distance_m=distance, max_avg_cost_cny=amount,
                           required_cuisines=details.required_cuisines or local.required_cuisines,
                           pending_questions=list(questions.values()))
    if prior:
        request.changed_fields = [field for field in ("city", "members", "origin", "max_avg_cost_cny",
                                  "max_distance_m", "required_cuisines") if getattr(prior, field) != getattr(request, field)]
    return AgentOutput(run_id=ctx.run_id, task_id=ctx.task_id, request_version=ctx.request_version,
                       agent_name="requirement", attempt=ctx.attempt, snapshot_id=ctx.snapshot_id,
                       success=True, data=request, missing_fields=list(questions),
                       next_actions=[after_request(request)])
