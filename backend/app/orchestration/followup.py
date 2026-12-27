"""Post-audit questions. Never change budgets or member preferences implicitly."""
import re

from backend.app.orchestration.allergy import allergies
from backend.app.services.reviews import preference_weights
from backend.app.orchestration.criteria import directed_votes
from backend.app.orchestration.criteria import exclusive, matches_cuisine

PRIORITY = "聚餐取舍优先"
EITHER = "两种菜系都可以"
PARTIAL = "同意查看部分匹配"


def resolution(req, prior, reply):
    if not prior:
        return
    unchanged = prior.members == req.members and prior.city == req.city
    if not unchanged:
        return
    choice = exclusive(req)
    answer = reply.strip(" 。！？!，,")
    if choice and any("这次优先" in q for q in prior.pending_questions):
        for c in choice:
            if re.fullmatch(r"(?:优先|优先考虑|选|就选|想吃|这次优先|那就)?"+re.escape(c)+r"(?:优先|吧)?", answer):
                req.preference_conflicts.append(PRIORITY + c)
                return
        if answer in ("都可以", "两种都可以", "都行", "均可", "随便", "都可以接受"):
            req.preference_conflicts.append(EITHER)
            return
    if any("是否接受部分匹配" in q for q in prior.pending_questions) and answer in (
            "接受", "同意", "可以", "接受部分匹配", "是", "可以接受"):
        req.preference_conflicts.append(PARTIAL)
        return
    req.preference_conflicts.extend(x for x in prior.preference_conflicts
                                    if x.startswith(PRIORITY) or x in (EITHER, PARTIAL))


def question(req, data, rec):
    if allergies(req) or any(m.restrictions for m in req.members):
        return None
    if not data.candidates:
        if data.pending_ids:
            return None
        return "现有硬性条件下没有候选餐厅，愿意调整哪一项限制？"
    if not rec.ranking:
        return "目前没有足够证据兼顾每个人的偏好，愿意调整哪一项要求？"
    choice = exclusive(req)
    if choice:
        if any(x.startswith(PRIORITY) or x == EITHER for x in req.preference_conflicts):
            return None
        shops = {r.business_id: r for r in data.candidates}
        names = []
        for c in choice:
            shop = next((shops[d.business_id] for d in rec.ranking
                         if matches_cuisine(shops[d.business_id].cuisine, c)), None)
            if shop:
                names.append(f"{c}可选{shop.name}")
        if len(names) == 2:
            return "，".join(names) + "。现有分类不能同时确认两种菜系。这次优先哪种，还是两种都可以？"
    if PARTIAL in req.preference_conflicts:
        return None
    top = rec.ranking[0]
    active = {(m.member_id, p) for m in req.members for p, w in preference_weights(m).items() if w}
    votes = [(m.preference, value) for m, pair, value in directed_votes(req, data.matches)
             if m.business_id == top.business_id and pair in active]
    if all(v != "FAIL" for _, v in votes) and all(s.lower > 0 for s in top.scores):
        return None
    gap = next((pref for pref, v in votes if v != "PASS"), "偏好")
    return f"暂时找不到兼顾每个人的选择，首选未能确认「{gap}」。是否接受部分匹配，或调整这项偏好？"
