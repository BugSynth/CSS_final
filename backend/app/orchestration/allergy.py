"""Local pending-only projection. Never publish a provisional score in ranking."""
import json
import re
import sqlite3
from contextlib import closing
import unicodedata
from pathlib import Path

from backend.app.orchestration.review_dishes import extract, review_notice
from backend.app.schemas.contracts import AllergyNotice, DishAlert, ReviewAllergyNotice

RULES = json.loads(Path(__file__).with_name("allergen-v1.json").read_text("utf8"))


def normalize(text):
    return "".join(unicodedata.normalize("NFKC", text).split()).casefold()


def allergies(request):
    return sorted({(m.member_id, normalize(r[:-2]).removeprefix("对"))
                   for m in request.members for r in m.restrictions if r.endswith("过敏")})


def preference_request(request):
    # Only the private sampling/scoring input omits allergy restrictions. Other limits stay intact.
    if not allergies(request):
        return request
    copy = request.model_copy(deep=True)
    for member in copy.members:
        member.restrictions = [r for r in member.restrictions if not r.endswith("过敏")]
    return copy


def notice(pairs, row, snapshot, key):
    names = set()
    raw = normalize((row or {}).get("dishes") or "")
    for token in raw.strip("{}").split(","):
        name, _, count = token.rpartition("=")
        if name and re.fullmatch("[0-9]+", count) and count.strip("0"):
            names.add(name)
    return count_names(pairs, names, snapshot, key)


def count_names(pairs, names, snapshot, key):
    alerts, direct, possible = [], set(), set()
    for member, allergen in pairs:
        hits = {name for name in names if allergen and allergen in name}
        inferred = {name for name in names - hits
                    if any(term in name for term in RULES["possible"].get(allergen, []))}
        direct.update(hits)
        possible.update(inferred)
        status = "explicit" if hits else "possible" if inferred else "no_match" if names else "no_data"
        alerts.append(DishAlert(member_id=member, allergen=allergen, status=status,
                                explicit=sorted(hits), possible=sorted(inferred)))
    return AllergyNotice(version=RULES["version"], source_ref=f"{snapshot}:{key}:dishes:0",
                         dish_count=len(names), explicit_count=len(direct),
                         possible_count=len(possible - direct), alerts=alerts)


def warning(info):
    parts = ["【过敏待核实】"]
    fallback = isinstance(info, ReviewAllergyNotice)
    if fallback:
        parts.append(f"推荐菜缺失，从{info.review_count}条去重评论中识别到{info.dish_count}个候选菜名。")
    for a in info.alerts:
        text = []
        if a.explicit:
            text.append("菜名明确命中：" + "、".join(a.explicit))
        if a.possible:
            text.append("可能含有：" + "、".join(a.possible))
        if fallback and a.allergen in info.ingredient_mentions:
            text.append("另有评论提到该过敏原，未计入菜品数")
        if not text:
            text.append("菜名未命中" if info.dish_count else ("未提取到菜名" if fallback else "无推荐菜数据"))
        parts.append(f"{a.member_id}（{a.allergen or '过敏原未明确'}）" + "，".join(text))
    parts.append("请向商家确认配料和交叉接触情况。分数仅表示偏好匹配。")
    return " ".join(parts)


def mark_pending(result, request, path, snapshot, insights=None):
    pairs = allergies(request)
    if not pairs or not result.success:
        return result
    samples = {}
    if insights:
        for ref in insights.evidence:
            if ref.field == "content" and ref.review_id is not None:
                if ref.snapshot_id != snapshot:
                    raise ValueError("Review snapshot mismatch")
                samples.setdefault(ref.business_id, set()).add(ref.review_id)
    rec = result.data
    rec.pending.extend(rec.ranking)
    rec.ranking.clear()
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        if db.execute("SELECT snapshot_id FROM metadata").fetchone() != (snapshot,):
            raise ValueError("Snapshot mismatch")
        db.row_factory = sqlite3.Row
        for d in rec.pending:
            key = d.business_id
            row = db.execute("SELECT * FROM business WHERE business_id=?", (key,)).fetchone()
            if not row:
                raise ValueError("Missing business for allergy assessment")
            d.allergy = notice(pairs, dict(row), snapshot, key)
            if not d.allergy.dish_count and key in samples:
                reviews = []
                for rid in sorted(samples[key]):
                    review = db.execute("SELECT content FROM review WHERE business_id=? AND review_id=?",
                                        (key, rid)).fetchone()
                    if not review or not review[0]:
                        raise ValueError("Missing or cross-store review")
                    reviews.append((rid, review[0]))
                count, dishes, mentions = extract(reviews, (term for _, term in pairs))
                if count:
                    base = count_names(pairs, set(dishes), snapshot, key)
                    d.allergy = review_notice(base, count, dishes, mentions, snapshot, key)
            d.constraints["restrictions"] = "UNKNOWN"
            detail = "全员未设置软偏好" if d.reason == "硬约束通过，全员未设置软偏好" else d.reason
            d.reason = warning(d.allergy) + " " + detail
    rec.pending.sort(key=lambda d: (d.group_score is None, -(d.group_score or 0), d.business_id))
    return result
