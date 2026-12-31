"""Recount dish names from snapshot data, independent of the pending projection."""
import re

from backend.app.orchestration.allergy import RULES, normalize
from backend.app.orchestration.review_dishes import VERSION, extract
from backend.app.schemas.contracts import AllergyNotice, DishAlert, ReviewAllergyNotice


def audit_notice(pairs, row, version, key, provider, review_ids):
    raw = normalize(row.get("dishes") or "").strip("{}")
    menu = sorted({name for name, count in re.findall(r"(?:^|,)([^,]+?)=([0-9]+)(?=,|$)", raw)
                   if any(c != "0" for c in count)})
    extra = {}
    if not menu and review_ids:
        # Rebuild from the audited sample, never from the recommender's proposed IDs or names.
        reviews = []
        for rid in review_ids:
            review = provider.get_review(version, rid)
            if not review or review["business_id"] != key or review["review_id"] != rid:
                raise ValueError("Mismatched dish review")
            reviews.append((rid, review["content"]))
        count, names, terms = extract(reviews, [term for _, term in pairs])
        if count:
            menu = sorted(names)
            extra = dict(review_count=count, review_dishes=names, ingredient_mentions=terms)
    explicit, possible, alerts = set(), set(), []
    for member, term in pairs:
        hits, uncertain = [], []
        for name in menu:
            if term and term in name:
                hits.append(name)
                explicit.add(name)
            elif any(word in name for word in RULES["possible"].get(term, [])):
                uncertain.append(name)
                possible.add(name)
        status = "no_match" if menu else "no_data"
        if uncertain:
            status = "possible"
        if hits:
            status = "explicit"
        alerts.append(DishAlert(member_id=member, allergen=term, status=status,
                                explicit=hits, possible=uncertain))
    model = ReviewAllergyNotice if extra else AllergyNotice
    source = VERSION if extra else "dishes:0"
    return model(version=RULES["version"] + ("+" + VERSION if extra else ""),
                 source_ref=f"{version}:{key}:{source}", dish_count=len(menu),
                 explicit_count=len(explicit), possible_count=len(possible.difference(explicit)),
                 alerts=alerts, **extra)
