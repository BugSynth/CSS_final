"""Load only bundled instructions. Never treat a user string as a skill path."""
import os
import re
from functools import lru_cache
from pathlib import Path

from backend.app.schemas.contracts import GroupRequest

PROFILES = ("legacy", "prompt", "skills")
NAMES = ("intent-understanding", "conversation-update", "member-management", "dietary-restrictions")


def profile():
    name = os.getenv("HEXI_REQUIREMENT_PROFILE", "skills")
    if name not in PROFILES:
        raise ValueError("invalid_requirement_profile")
    return name


def select(text: str, prior: GroupRequest | None):
    names = [NAMES[0]]
    if prior:
        names.append(NAMES[1])
    names.append(NAMES[2])
    if (re.search("过敏|忌|素食|纯素|吃素|不吃|不能吃|禁食|清真|乳糖|麸质|蛋奶|海鲜", text)
            or prior and any(m.restrictions for m in prior.members)):
        names.append(NAMES[3])
    return tuple(names)


@lru_cache(maxsize=len(NAMES))
def instruction(name: str):
    return load_instruction(Path(__file__).parent, name, NAMES)


def load_instruction(root, name, allowed):
    if name not in allowed:
        raise ValueError("unknown_skill")
    content = (root / name / "SKILL.md").read_text(encoding="utf8")
    meta, boundary, body = content.partition("\n---\n")
    if not boundary or not body.strip() or f"name: {name}" not in meta.splitlines():
        raise ValueError("invalid_skill")
    return f"[{name}]\n{body.strip()}"


def instructions(text, prior):
    return "\n".join(instruction(name) for name in select(text, prior)) + "\n"
