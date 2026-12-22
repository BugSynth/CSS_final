import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from backend.app.schemas.api import AgentInput, AgentOutput, Conflict, CreateSession, Health, UserMessage

FIXTURE = json.loads((Path(__file__).parent / "fixtures/day2.json").read_text(encoding="utf8"))


def test_http_examples():
    for case in ("create", "waiting", "cross_store"):
        assert CreateSession(**FIXTURE[case]).snapshot_id == Health().snapshot_id
    assert UserMessage(**FIXTURE["budget"]).request_version == 1
    assert UserMessage(**FIXTURE["origin"]).message
    assert Conflict(**FIXTURE["stale"]).request_version == 2
    context = AgentInput(**FIXTURE["standalone"]).context
    output = AgentOutput(run_id=context.run_id, task_id=context.task_id, request_version=1,
                         agent_name="requirement", success=False, errors=["missing message"])
    assert output.snapshot_id == context.snapshot_id


def test_reject_live_snapshot_and_empty_identifiers():
    with pytest.raises(ValidationError):
        CreateSession(message="normal", snapshot_id="dianping-cn-v1")
    for field in ("task_id", "run_id", "session_id", "snapshot_id"):
        with pytest.raises(ValidationError):
            AgentInput(context={**FIXTURE["standalone"]["context"], field: " "})
