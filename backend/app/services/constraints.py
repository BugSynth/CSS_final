"""Shared hard checks for retrieval and independent rescoring of supplied rows."""

CUISINES = set("本帮菜 川菜 粤菜 湘菜 火锅 江浙菜 东北菜 日本料理 日料 韩国料理 自助餐 烧烤 西餐 海鲜 家常菜".split())


def cuisine_name(value):
    return "日本料理" if value == "日料" else value


def cuisine_matches(actual, wanted):
    return cuisine_name(actual) == cuisine_name(wanted) or (wanted == "火锅" and actual.endswith("火锅"))


def constraints(request, shop):
    checks = {"city": "PASS" if shop.city == request.city else "FAIL"}
    known = shop.cuisine not in {"", "未知", "其他", "其它"}
    if request.required_cuisines:
        hit = any(cuisine_matches(shop.cuisine, c) for c in request.required_cuisines)
        checks["required_cuisines"] = "UNKNOWN" if not known else ("PASS" if hit else "FAIL")
    for field, value, cap in (
        ("max_avg_cost_cny", shop.avg_cost_cny, request.max_avg_cost_cny),
        ("max_distance_m", shop.distance_m, request.max_distance_m),
    ):
        if cap is not None:
            checks[field] = "UNKNOWN" if value is None else ("PASS" if value <= cap else "FAIL")
    for member in request.members:
        for restriction in member.restrictions:
            # A cuisine exclusion applies to the restaurant category only.
            # Never infer ingredient or allergen safety from a different category.
            verdict = "UNKNOWN"
            excluded = restriction.removeprefix("不吃").strip()
            if known and excluded in CUISINES:
                if cuisine_matches(shop.cuisine, excluded):
                    verdict = "FAIL"
                elif excluded != "海鲜":
                    verdict = "PASS"
            checks[f"restrictions/{member.member_id}/{restriction}"] = verdict
    return checks
