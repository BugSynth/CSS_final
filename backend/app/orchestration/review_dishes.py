"""Offline rules for review mentions, not menu availability or ingredient guarantees."""
import json
import re
import unicodedata
from collections import defaultdict
from pathlib import Path

from backend.app.schemas.contracts import ReviewAllergyNotice

RULES = json.loads(Path(__file__).with_name("review-dishes-v1.json").read_text("utf8"))
VERSION = RULES["version"]
_NAMES = sorted(set(RULES["names"]), key=lambda s: (-len(s), s))
_DISH = re.compile("|".join(map(re.escape, _NAMES)))
_BEFORE = tuple(RULES["exclude_before"])
_AFTER = tuple(RULES["exclude_after"])


def supported(text, start, end):
    return not (text[:start].rstrip().endswith(_BEFORE) or text[end:].lstrip().startswith(_AFTER))


def extract(reviews, allergens):
    """Use one vote per normalized review. Prefer the smallest review ID on duplicates."""
    seen = set()
    dishes, ingredients = defaultdict(list), defaultdict(list)
    terms = sorted(set(allergens) - {""})
    for rid, raw in sorted(reviews):
        text = " ".join(unicodedata.normalize("NFKC", raw).casefold().split())
        if not text or text in seen:
            continue
        seen.add(text)
        names = set()
        spans = []
        for match in _DISH.finditer(text):
            spans.append(match.span())
            if supported(text, *match.span()):
                names.add(match.group())
        for name in sorted(names):
            dishes[name].append(rid)
        # A standalone ingredient mention cannot create a dish or increase dish hits.
        for term in terms:
            for m in re.finditer(re.escape(term), text):
                if any(a <= m.start() and m.end() <= b for a, b in spans):
                    continue
                if supported(text, *m.span()):
                    ingredients[term].append(rid)
                    break
    return len(seen), dict(sorted(dishes.items())), dict(sorted(ingredients.items()))


def dish_highlights(raw, reviews, limit=5):
    """Historical votes first. Otherwise show names repeated in distinct sampled reviews."""
    counts = {}
    for entry in (raw or "").strip("{}").split(","):
        name, _, votes = entry.strip().rpartition("=")
        name = name.strip()
        if name and len(votes) <= 9 and votes.isascii() and votes.isdigit() and int(votes):
            counts[name] = max(counts.get(name, 0), int(votes))
    source = "dishes"
    if not counts:
        source = "reviews"
        _, names, _ = extract(reviews, ())
        counts = {name: len(ids) for name, ids in names.items() if len(ids) >= 2}
    return [{"name": name, "count": counts[name], "source": source}
            for name in sorted(counts, key=lambda n: (-counts[n], n))[:limit]]


def review_notice(base, count, dishes, mentions, snapshot, key):
    return ReviewAllergyNotice(**(base.model_dump() | {
        "version": base.version + "+" + VERSION,
        "source_ref": f"{snapshot}:{key}:{VERSION}",
        "review_count": count,
        "review_dishes": dishes,
        "ingredient_mentions": mentions,
    }))


def review_excerpt(content, info, rid):
    """Keep the 240-character detail limit, centering late mentions instead of losing them."""
    if not isinstance(info, ReviewAllergyNotice) or len(content) <= 240:
        return content[:240]
    positions = []
    for index in (info.ingredient_mentions, info.review_dishes):
        for word, ids in index.items():
            if rid in ids:
                pos = content.find(word)
                if pos >= 0:
                    positions.append((pos, pos + len(word)))
    if not positions or max(end for _, end in positions) <= 240:
        return content[:240]
    # Several mentions may be far apart. Mark breaks explicitly, without fetching more text.
    windows = []
    for start, end in sorted(positions):
        a, b = max(0, start - 18), min(len(content), end + 18)
        if windows and a <= windows[-1][1]:
            windows[-1] = (windows[-1][0], max(windows[-1][1], b))
        else:
            windows.append((a, b))
    return ("…" + "…".join(content[a:b] for a, b in windows))[:239] + "…"
