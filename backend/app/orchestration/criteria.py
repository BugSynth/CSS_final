"""Versioned vocabulary and weights. Shared by the scorer and independent audit."""
import re
from contextlib import contextmanager
from contextvars import ContextVar
from backend.app.services.constraints import cuisine_matches as matches_cuisine
from backend.app.services.reviews import _ALIASES, _CUISINES


def directed_votes(request, matches):
    dislikes = {(m.member_id, p) for m in request.members for p in m.dislikes}
    reverse = {"PASS": "FAIL", "FAIL": "PASS", "UNKNOWN": "UNKNOWN"}
    for match in matches:
        pair = match.member_id, match.preference
        raw = match.verdict if match.evidence_refs else "UNKNOWN"
        yield match, pair, reverse[raw] if pair in dislikes else raw


LEGACY = "hybrid-explicit-first-v1"
V2 = "hybrid-explicit-first-v2"
VERSION = "hybrid-explicit-first-v3"
HYBRID_VERSIONS = (LEGACY, V2, VERSION)
_scoring = ContextVar("scoring_config", default=VERSION)
_archived = ContextVar("archived_reviews", default=False)


def direct_reviews():
    return not _archived.get()


def scoring_version():
    return _scoring.get()


@contextmanager
def legacy_replay(version=LEGACY):
    """Pin archived experiments without changing production defaults or other requests."""
    token = _scoring.set(version)
    archived = _archived.set(True)
    try:
        yield
    finally:
        _archived.reset(archived)
        _scoring.reset(token)


QUALITY_WEIGHTS = {"flavor": 20, "service": 10, "environment": 10}
OVERLAP = {"口味": "flavor", "服务": "service", "环境": "environment", "安静": "environment"}


def residual_weights(active):
    excluded = {OVERLAP.get(_ALIASES.get(p, p)) for _, p in active}
    return {field: w for field, w in QUALITY_WEIGHTS.items() if field not in excluded}


# Prefer a meal venue when the request actually specifies a meal. These
# snapshot labels are a retrieval hint, never a claim about an individual menu.
SNACK_CATEGORIES = frozenset({
    "酒吧", "面包", "面包甜点", "面包糕点", "面包西点", "甜品饮品", "甜品饮料", "饮品",
    "港台甜品", "西式甜点", "冰淇淋", "咖啡厅", "更多咖啡厅", "茶馆", "香啡缤",
})
MEAL = re.compile(r"正餐|聚餐|家宴|吃饭|早[餐饭]|午[餐饭]|晚[餐饭]|夜宵|中饭")
SPECIAL = re.compile(r"酒吧|喝酒|鸡尾酒|面包|蛋糕|甜[点品]|饮[料品]|奶茶|冰淇淋|咖啡|茶馆|喝茶|下午茶")


def meal_first(req):
    if req.required_cuisines or cuisines(req):
        return False
    for turn in reversed(req.original_text.splitlines()):
        if SPECIAL.search(turn):
            return False
        if MEAL.search(turn):
            return True
    return False


def snack_category(cuisine):
    return cuisine in SNACK_CATEGORIES or cuisine.endswith(("咖啡", "咖啡厅", "咖啡馆"))


def score_note(failures, target, cost):
    note = f"。明确冲突 {failures} 项" if failures else ""
    if target:
        note += "。人均消费（未知）" if not cost else f"。期望人均匹配 {min(1, target / cost):.1%}"
    return note


QUALITY = ("flavor", "service", "environment")
SIGNAL = re.compile("安静|清静|不吵(?:闹)?|不嘈杂")
LIMITED = re.compile(
    "心想|希望|想要|要是|如果|但愿|以为|想找|为了|打算|想必|期望|应该会|"
    "包[厢房间]|小房间|门一关|关门|楼梯|楼上|二楼|楼下|雅间|隔间|"
    "工作日|周末|中午|午间|午后|晚间|人.{0,4}(?:少|不多)|客人.{0,3}少|生意不是|非高峰|错峰|过了饭点|"
    "周围|周边|附近很|外面很|门口很"
)


def direct_quiet(text):
    return any(not LIMITED.search(text[max(0, hit.start()-20):hit.end()+8])
               for hit in SIGNAL.finditer(text))


def cuisines(request):
    return sorted({p for m in request.members for p, w in m.preferences.items() if w > 0 and p in _CUISINES})


def exclusive(request):
    """Only sole, disjoint cuisine wishes with no other soft criteria."""
    if any(m.dislikes for m in request.members):
        return ()
    wishes = [[p for p, w in m.preferences.items() if w] for m in request.members if m.preferences]
    if len(wishes) == 2 and all(len(w) == 1 and w[0] in _CUISINES for w in wishes):
        a, b = (w[0] for w in wishes)
        if not matches_cuisine(a, b) and not matches_cuisine(b, a):
            return a, b
    return ()


def dimensions(req):
    """Yield member id and normalized inputs for the secondary score, never the primary."""
    for member in [m for m in req.members if m.preferences or m.dislikes] or [None]:
        weights = {"flavor": 20, "service": 10, "environment": 10}
        if req.target_avg_cost_cny:
            weights["price"] = 10
        if member:
            clauses = [c for c in re.split(r"[，,。；;\n]", req.original_text)
                       if c.startswith(member.member_id)]
            for p in member.dislikes:
                weights[("preference", p)] = 20
            for pref, number in member.preferences.items():
                if not number:
                    continue
                clause = next((c for c in reversed(clauses) if pref in c), "")
                strength = number
                if number == 1 and "喜欢" in clause and pref + "权重" not in clause:
                    strength = 1.5
                aspect = _ALIASES.get(pref, pref)
                quality = {"口味": "flavor", "服务": "service", "环境": "environment"}.get(aspect)
                if quality:
                    weights[quality] = (20 if quality == "flavor" else 10) * strength
                else:
                    if aspect == "安静":
                        weights.pop("environment", None)
                    base = 10 if aspect in ("安静", "性价比", "少排队", "清蒸", "少油", "清淡") else 20
                    weights[("preference", pref)] = base * strength
        yield member.member_id if member else None, weights
