"""Local-only coordinate lookup. No geocoding, route inference or network fallback."""
import math
import re
import sqlite3

from backend.app.schemas.contracts import Origin
from backend.app.services.dianping import DianpingSnapshotProvider

START = re.compile(r"(?:从|由)([^，。；,;\n]{1,90}?)(?:出发|动身)|以([^，。；,;\n]{1,90}?)为起点|(?:起点|出发点)(?:改为|改成|是|为|在|[:：])([^，。；,;\n]{1,90})")
MODE = re.compile(r"步行|走路|骑行|骑车|驾车|开车|打车|公交|地铁|自驾|公共交通|通勤|车程|路程")
CANCEL = re.compile(r"取消距离(?:限制|上限)?|不限制距离|不限距离|距离不限|忽略距离")
USE_LINE = re.compile(r"(?:改按|只看|改成|仅按|接受)直线距离|取消交通限制|不限制交通方式")
ROUTE_NOTE = "当前快照无法核验交通路线或耗时"


def coordinates(row):
    lat, lon = row.get("latitude"), row.get("longitude")
    if not all(isinstance(v, (int, float)) and math.isfinite(v) for v in (lat, lon)):
        return None
    if not (-90 <= lat <= 90 and -180 <= lon <= 180) or (lat == 0 and lon == 0):
        return None
    return lat, lon


def lookup_origin(path, version, city, label):
    """Only accept a unique, same-city, same-snapshot business."""
    if not city:
        return None
    by_id = re.fullmatch(r"门店编号\s*([A-Za-z0-9_-]{1,64})", label)
    try:
        with DianpingSnapshotProvider(path).reader(version) as reader:
            if by_id:
                row = reader.get_business(version, by_id[1])
            else:
                rows = reader.db.execute(
                    "SELECT city,latitude,longitude FROM business WHERE city=? AND trim(name)=? LIMIT 2",
                    (city, label)).fetchall()
                row = dict(rows[0]) if len(rows) == 1 else None
            point = coordinates(row) if row and row["city"].strip() == city else None
    except (ValueError, sqlite3.Error, OSError):
        return None
    return Origin(latitude=point[0], longitude=point[1], coordinate_system=version) if point else None


_DIGITS = "零一二三四五六七八九"
_LENGTH = re.compile(r"([-−负]?\s*(?:\d+(?:\.\d+)?|[零一二两三四五六七八九十百]+))\s*(公里|千米|米|km|m)(?![a-z]|饭|粉|线)", re.I)


def meters(match):
    raw = match[1].strip().replace("两", "二")
    if raw.startswith(("-", "−", "负")):
        return None
    if raw[0].isdigit():
        value = float(raw)
    else:
        # Reject ambiguous abbreviations such as 一百五 and ask for digits.
        parts = re.fullmatch(r"(?:([一二三四五六七八九])百)?(?:([一二三四五六七八九]?)十)?(零?[一二三四五六七八九])?", raw)
        if not parts or (parts[1] and parts[2] is None and parts[3] and len(parts[3]) == 1):
            return None
        value = _DIGITS.index(parts[1] or "零") * 100
        if parts[2] is not None:
            value += _DIGITS.index(parts[2] or "一") * 10
        value += _DIGITS.index((parts[3] or "零")[-1])
    return value * (1000 if match[2].lower() in ("公里", "千米", "km") else 1)


def location_request(inputs, city, path, questions):
    prior, text, version = inputs.request, inputs.message, inputs.context.snapshot_id
    same_city = prior and prior.city == city
    origin = inputs.origin or (prior.origin if same_city else None)
    if origin and (origin.coordinate_system != version or not coordinates(origin.model_dump())):
        origin = None
    distance = prior.max_distance_m if prior else None
    pending = prior.pending_questions if prior else []
    if CANCEL.search(text):
        return None, None

    starts = [m.group(1) or m.group(2) or m.group(3) for m in START.finditer(text)]
    unresolved = any("未能唯一定位起点" in q for q in pending)
    if starts and not inputs.origin:
        origin = lookup_origin(path, version, city, starts[0].strip()) if len(starts) == 1 else None
    if not origin and (starts or unresolved):
        questions["origin"] = "未能唯一定位起点。请用同城门店全名或“以门店编号…为起点”，也可回复“取消距离限制”。"

    match = _LENGTH.search(START.sub("", text))
    prior_route = next((q for q in pending if q.startswith(ROUTE_NOTE)), None)
    mode = MODE.search(START.sub("", text))
    # A route length is not a straight-line cap. Do not recover a rejected
    # length from a prior turn when the user later changes transport mode.
    route = mode is not None and not USE_LINE.search(text)
    if route or (prior_route and not USE_LINE.search(text) and "直线距离" not in text):
        questions["transport"] = (f"{ROUTE_NOTE}（{mode[0]}）。可回复“改按直线距离 2 公里”并指定同城门店起点，或“取消距离限制”。"
                                  if route else prior_route)
    if match and (not route or "直线距离" in text):
        amount = meters(match)
        if amount is not None and math.isfinite(amount) and amount > 0:
            distance = amount
        else:
            questions["max_distance_m"] = "距离上限是多少米或公里？请给出大于零的数值。"
    elif (re.search(r"距离\s*\d+(?:\.\d+)?\s*(?:以内|之内|以下|$)", text)
          or any("距离上限是多少" in q for q in pending)
          or (prior_route and USE_LINE.search(text) and not distance)):
        questions["max_distance_m"] = "距离上限是多少米或公里？请带单位。"
    if distance is not None and not origin:
        questions.setdefault("origin", "距离筛选需要同源起点坐标。可指定同城门店全名作为起点，或回复“取消距离限制”。")
    return origin, distance
