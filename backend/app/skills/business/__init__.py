"""Fixed, role-specific playbooks. No user strings enter the instruction path."""
import os
from functools import lru_cache
from pathlib import Path

from backend.app.services.reviews import preference_weights, review_aspect
from backend.app.skills.requirement import load_instruction

ROUTES = {
    "restaurant": ("snapshot-search", "review-counterexamples"),
    "recommendation": ("grounded-decision", "group-tradeoff"),
    "verification": ("independent-audit",),
}
DIET = "dietary-uncertainty"
NAMES = frozenset(name for route in ROUTES.values() for name in route) | {DIET}


def select(role, request):
    profile = os.getenv("HEXI_BUSINESS_PROFILE", "skills")
    if profile == "legacy":
        return ()
    if profile != "skills":
        raise ValueError("invalid_business_profile")
    names = ROUTES[role]
    if role == "restaurant" and not any(review_aspect(p) for m in request.members for p in preference_weights(m)):
        names = names[:1]
    if role == "recommendation" and len(request.members) < 2:
        names = names[:1]
    if any(m.restrictions for m in request.members):
        names += (DIET,)
    return names


@lru_cache(maxsize=len(NAMES))
def instruction(name):
    return load_instruction(Path(__file__).parent, name, NAMES)
