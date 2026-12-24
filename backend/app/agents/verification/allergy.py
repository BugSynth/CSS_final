"""Recount dish names from snapshot data, independent of the pending projection."""
import re

from backend.app.orchestration.allergy import RULES, normalize
from backend.app.schemas.contracts import AllergyNotice, DishAlert


def audit_notice(pairs, row, version, key):
    raw = normalize(row.get("dishes") or "").strip("{}")
    menu = sorted({name for name, count in re.findall(r"(?:^|,)([^,]+?)=([0-9]+)(?=,|$)", raw)
                   if any(c != "0" for c in count)})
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
    return AllergyNotice(version=RULES["version"], source_ref=f"{version}:{key}:dishes:0",
                         dish_count=len(menu), explicit_count=len(explicit),
                         possible_count=len(possible.difference(explicit)), alerts=alerts)
