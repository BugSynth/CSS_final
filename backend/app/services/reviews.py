"""Offline Chinese aspect signals. Raw text stays inside the snapshot reader."""
import re
import sqlite3
from collections import defaultdict
from contextlib import closing

from backend.app.schemas.contracts import AspectEvidence, DirectEvidence, GroupRequest, MemberMatch, RestaurantInsights
from backend.app.services.constraints import CUISINES, cuisine_matches

from backend.app.services.dianping import DB
from backend.app.services.search import review_ids
from backend.app.schemas.contracts import EvidenceRecord

_CUISINES = CUISINES

# Positive and negative expressions are evaluated per clause. Overlapping
# expressions consume the longest explicit negative phrase before its suffix.
_RULES = {
    "安静": (r"安静|清静|不吵(?:闹)?|不嘈杂", r"吵闹|嘈杂|喧闹|太吵|很吵|有点吵|特别吵|非常吵"),
    "口味": (r"好吃|美味|(?:味道|口味)(?:也|还|都)?(?:很|真|非常|挺|蛮)?(?:好(?!像)|棒|不错|赞)", r"难吃|(?:味道|口味)(?:很差|不好|糟糕|太差|差)"),
    "服务": (r"服务(?:员|态度)?(?:也|都)?(?:很|非常|特别|挺|相当)?(?:好(?!像)|棒|热情|周到|不错|到位|细心|亲切)",
           r"服务(?:员|态度)?(?:也|都)?(?:很|非常|特别|太)?(?:差|糟糕|不好|冷淡|恶劣|不热情|不耐烦)"),
    "环境": (r"环境(?:也|还|倒是)?(?:很|非常|挺|相当|蛮)?(?:好(?!像)|优雅|舒适|不错|干净|优美|幽雅|整洁|舒服|雅致)", r"环境(?:也|还)?(?:很|非常|太)?(?:差|脏|不好|糟糕|不干净)"),
    "少排队": (r"不用排队|无需排队|不排队|不用等位|没排队", r"排队很久|排了很久|等位很久|排队太久|排长队"),
    "性价比": (r"性价比(?:很|非常)?高|价格实惠|物美价廉|很划算", r"性价比(?:很|非常)?低|太贵|不划算|价格虚高"),
}
_PATTERNS = {
    name: re.compile(f"(?P<negative>{negative})|(?P<positive>{positive})")
    for name, (positive, negative) in _RULES.items()
}
# Most clauses contain no supported signal. Derive the fast rejection test from
# exactly the same expressions, preserving aspect order and overlapping hits.
_ANY_SIGNAL = re.compile("|".join(expr for pair in _RULES.values() for expr in pair))
_ALIASES = {"好吃": "口味", "味道好": "口味", "服务好": "服务", "环境好": "环境",
            "不用排队": "少排队", "性价比高": "性价比"}



def review_aspect(preference):
    name = _ALIASES.get(preference, preference)
    return name if name in _RULES else None


def _signals(text):
    for clause in re.split(r"[，。！？、；,;!?\n]|但是|不过|然而", text):
        if not _ANY_SIGNAL.search(clause):
            continue
        for aspect, pattern in _PATTERNS.items():
            for hit in pattern.finditer(clause):
                prefix = clause[:hit.start()]
                if re.search(r"(?:不是|并非|不算|谈不上|没有|没觉得|不觉得|说不上).{0,4}$", prefix):
                    continue
                if re.match(r"不到|不了|不起来|个鬼|在哪里|吗", clause[hit.end():]):
                    continue
                positive = hit.lastgroup == "positive"
                if re.search(r"(?:不|没|并不)(?:太|够|很|怎么|那么|特别|算)?$", prefix):
                    if not positive or hit.group().startswith(("不", "没", "无需")):
                        continue
                    positive = False
                yield aspect, positive


def review_signals(content, aspects, *, direct=False):
    """Per-comment direction for cited aspects only. A signal alone proves no consensus."""
    hits = defaultdict(set)
    for aspect, sign in (scoped_signals if direct else _signals)(content):
        if aspect in aspects:
            votes = hits[aspect]
            if sign is not None:
                votes.add(sign)
    return {key: "limited" if not signs else "mixed" if len(signs) > 1 else "positive" if True in signs else "negative"
            for key, signs in hits.items()}


# Avoid treating “性价比” and “比较安静” as comparisons to another venue.
_OTHER_STORE = re.compile(
    r"其[它他].{0,5}(?:店|餐厅)|(?:(?<!性价)比(?!较)|不如).{0,10}(?:店|餐厅|馆)|隔壁|别家|别的店"
)
_CONDITIONAL_QUIET = re.compile(r"人不(?:是)?(?:太|很)?多|人少|没什么人|人很少|人比较少|没几个人|人流量小")


def scoped_signals(content):
    """None records a mention without casting a vote about this restaurant."""
    from backend.app.orchestration.criteria import LIMITED

    for sentence in re.split(r"[。！？!?\n；;]", content):
        if not _ANY_SIGNAL.search(sentence):
            continue
        other = _OTHER_STORE.search(sentence)
        for aspect, sign in _signals(sentence):
            limited = other or (aspect == "安静" and (
                _CONDITIONAL_QUIET.search(sentence) or LIMITED.search(sentence)))
            yield aspect, None if limited else sign


def _features(key, samples, *, direct=False):
    votes = defaultdict(dict)
    seen = set()
    for ref, content, timestamp in samples:
        text = re.sub(r"\s+", "", content.strip())
        if not text or text in seen:
            continue
        seen.add(text)
        for aspect, positive in (scoped_signals if direct else _signals)(content):
            signs, _ = votes[aspect].setdefault(ref, (set(), timestamp))
            if positive is not None:
                signs.add(positive)
    for aspect, hits in votes.items():
        signs = set.union(*(entry[0] for entry in hits.values()))
        times = [t for _, t in hits.values() if t and t > 0]
        verdict = "UNKNOWN"
        if len(hits) >= 2 and len(signs) == 1:
            verdict = "PASS" if True in signs else "FAIL"
        counts = {}
        if direct:
            groups = [vote for vote, _ in hits.values()]
            pos, neg = groups.count({True}), groups.count({False})
            limited = groups.count(set())
            size = len(groups) - limited
            counts = dict(positive=pos, negative=neg, mixed=size-pos-neg, limited=limited)
            # Two consistent reviews, or a clear majority in a larger sample.
            # Mixed reviews stay in the denominator and never vote twice.
            verdict = "UNKNOWN"
            if size >= 2 and (max(pos, neg) == size or (size >= 5 and max(pos, neg)*5 >= size*4)):
                verdict = "PASS" if pos > neg else "FAIL"
        model = DirectEvidence if direct else AspectEvidence
        yield model(
            **counts, business_id=key, aspect=aspect, sample_size=len(hits), verdict=verdict,
            evidence_refs=list(hits), start_ms=min(times, default=None), end_ms=max(times, default=None),
        )


def _tags(raw):
    # Keep exact labels only. A missing historical mention is not a rejection.
    for pair in (raw or "").strip("{}").split(","):
        name, _, count = pair.strip().rpartition("=")
        if name and count.isdecimal() and int(count) >= 2:
            yield name


def preference_weights(member):
    return member.preferences | dict.fromkeys(member.dislikes, 1.0)


def _needs_more(member, initial, key, shop, tag_refs, cuisine_refs):
    """Expand only for a member with zero coverage and a resolvable gap."""
    gap = False
    for pref, weight in preference_weights(member).items():
        if not weight:
            continue
        aspect = _ALIASES.get(pref, pref)
        if aspect in _RULES:
            feature = initial.get(aspect)
            if feature and feature.verdict != "UNKNOWN":
                return False
            if not feature or feature.sample_size - getattr(feature, "limited", 0) < 2:
                gap = True
        elif (key, pref) in tag_refs or (
            key in cuisine_refs and shop.cuisine not in {"", "未知", "其他", "其它"}
            and (pref == shop.cuisine or pref in CUISINES)
        ):
            return False
    return gap


def _read_reviews(db, evidence):
    # Bound SQL parameters and keep the input order for subsequent feature extraction.
    ids = list(dict.fromkeys(ref.review_id for ref in evidence if ref.field == "content"))
    rows = {}
    for offset in range(0, len(ids), 500):
        batch = ids[offset:offset + 500]
        query = "SELECT review_id,business_id,content,time_ms FROM review WHERE review_id IN ({})"
        for row in db.execute(query.format(",".join("?" for _ in batch)), batch):
            rows[row[0]] = row[1:]
    return rows


def analyze_reviews(request: GroupRequest, insights: RestaurantInsights, *, path=DB,
                    expand_to: int | None = None, direct=False) -> RestaurantInsights:
    """Recheck evidence ownership, replace derived values, and retain the original sample."""
    if expand_to is not None and expand_to < 1:
        raise ValueError("Invalid review cap")
    evidence = list(insights.evidence)
    samples = defaultdict(list)
    tag_refs = {}
    wanted = {_ALIASES.get(p, p) for m in request.members for p, w in preference_weights(m).items() if w}
    aspects_needed = wanted.intersection(_RULES)
    cuisine_refs = {}
    seen = set()
    candidates = {c.business_id: c for c in insights.candidates}
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute("BEGIN")
        version, source = db.execute("SELECT snapshot_id,source_type FROM metadata").fetchone()
        if version != insights.sampling_manifest.snapshot_id:
            raise ValueError("Snapshot version mismatch")
        reviews = _read_reviews(db, evidence)
        for ref in insights.evidence:
            key = ref.business_id
            if (key not in candidates or ref.source_type != source or ref.snapshot_id != version
                    or ref.evidence_id in seen):
                raise ValueError(f"Invalid evidence: {ref.evidence_id}")
            seen.add(ref.evidence_id)
            if ref.field == "content":
                row = reviews.get(ref.review_id)
                if not row or row[0] != key:
                    raise ValueError(f"Missing or cross-store review: {ref.evidence_id}")
                samples[key].append((ref.evidence_id, row[1], row[2]))
            elif ref.review_id is not None:
                raise ValueError("Unexpected review field")
            elif ref.field == "cuisine":
                row = db.execute("SELECT cuisine FROM business WHERE business_id=?", (key,)).fetchone()
                if not row or row[0].strip() != candidates[key].cuisine:
                    raise ValueError(f"Cuisine mismatch: {key}")
                cuisine_refs[key] = ref.evidence_id

        indexed = {(r.business_id, r.field, r.review_id): r.evidence_id for r in evidence}

        if len(indexed) != len(evidence):
            raise ValueError("Duplicate evidence source")

        def cite(key, field, line=None):
            identity = (key, field, line)
            if identity not in indexed:
                rid = f"{version}:{key}:{field}:{line or 0}"
                if rid in seen:
                    raise ValueError("Evidence ID collision")
                evidence.append(EvidenceRecord(evidence_id=rid, source_type=source,
                    snapshot_id=version, business_id=key, field=field, review_id=line))
                indexed[identity] = rid
                seen.add(rid)
            return indexed[identity]

        unchanged_features = {}
        columns = {col[1] for col in db.execute("PRAGMA table_info(business)")}
        for key in candidates:
            if wanted - aspects_needed - CUISINES:
                row = db.execute("SELECT * FROM business WHERE business_id=?", (key,)).fetchone()
                for field in ("atmosphere", "special", "dishes"):
                    if row and field in columns:
                        for label in sorted(_tags(row[field])):
                            if label in wanted and label not in _RULES and label not in CUISINES:
                                tag_refs[key, label] = cite(key, field)
            if not aspects_needed or not expand_to or len(samples[key]) >= expand_to:
                continue
            initial = {f.aspect: f for f in _features(key, samples[key], direct=direct)}
            unchanged_features[key] = initial
            if not any(_needs_more(m, initial, key, candidates[key], tag_refs, cuisine_refs)
                       for m in request.members):
                continue
            ids = review_ids(db, version, insights.sampling_manifest.seed, key, expand_to)
            for line in ids:
                if len(samples[key]) >= expand_to:
                    break
                if (key, "content", line) in indexed:
                    continue
                text, time = db.execute(
                    "SELECT content,time_ms FROM review WHERE review_id=? AND business_id=?",
                    (line, key)).fetchone()
                unchanged_features.pop(key, None)
                samples[key].append((cite(key, "content", line), text, time))

    features, matches = [], []
    for key, shop in candidates.items():
        aspects = unchanged_features.get(key)
        if aspects is None:
            aspects = {f.aspect: f for f in _features(key, samples[key], direct=direct)}
        features.extend(aspects.values())
        for member in request.members:
            for preference in preference_weights(member):
                feature = aspects.get(_ALIASES.get(preference, preference))
                verdict, refs = "UNKNOWN", []
                if feature:
                    verdict, refs = feature.verdict, feature.evidence_refs
                elif (key, preference) in tag_refs:
                    verdict, refs = "PASS", [tag_refs[key, preference]]
                elif key in cuisine_refs and shop.cuisine not in {"", "未知", "其他", "其它"} and (preference == shop.cuisine or preference in CUISINES):
                    hit = cuisine_matches(shop.cuisine, preference)
                    verdict = "PASS" if hit else "FAIL"
                    refs = [cuisine_refs[key]]
                matches.append(MemberMatch(member_id=member.member_id, business_id=key,
                                           preference=preference, verdict=verdict, evidence_refs=refs))
    return insights.model_copy(update={"evidence": evidence, "review_features": features, "matches": matches})
