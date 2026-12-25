"""Shared, bounded DSH call for typed model responses."""

from typing import TypeVar

from pydantic import BaseModel, ValidationError

from backend.app.harness import dsh
from backend.app.schemas.contracts import Role

T = TypeVar("T", bound=BaseModel)


class ModelError(Exception):
    """A short error code safe to return without prompts or credentials."""


def call_model(role: Role, prompt: str, schema: type[T], *, timeout: int = 55, trace=None) -> T:
    if not 0 < timeout <= 120:
        raise ValueError("Model timeout must be in (0, 120]")
    try:
        answer, events = dsh.run_agent(role, prompt, timeout=timeout)
        if trace is not None:
            trace.extend(events)
    except TimeoutError:
        raise ModelError("model_timeout") from None
    except (OSError, RuntimeError, ValueError):
        raise ModelError("model_unavailable") from None
    try:
        raw = answer.strip().removeprefix("```json").removesuffix("```").strip()
        return schema.model_validate_json(raw)
    except ValidationError:
        raise ModelError("invalid_model_response") from None
