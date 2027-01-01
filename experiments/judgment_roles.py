"""Compare four isolated DSH calls to the real desktop snapshot group, using loopback replies."""
import argparse
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from fastapi.testclient import TestClient

from backend.app.main import create_app
from backend.app.orchestration.local import OUTPUTS, SNAPSHOT_ID
from experiments.judgment_pairs import loopback, pairs, runner


def run():
    message = pairs.CASES["normal"][0][0]
    with TemporaryDirectory() as folder, loopback() as server, \
         patch.dict(os.environ, HEXI_BUSINESS_PROFILE="skills"), \
         TestClient(create_app(session_path=Path(folder)/"session.db")) as api:
        server.edit, server.pick = False, 0
        # Prepare each input with the deterministic engine, independent of all other probes.
        def group(mode):
            response = api.post("/api/sessions", json=dict(mode=mode, message=message, snapshot_id=SNAPSHOT_ID))
            response.raise_for_status()
            return response.json()

        baseline = group("local")
        if baseline["status"] != "completed" or not baseline["recommendation"]["ranking"]:
            raise ValueError("missing reference ranking")
        rows = []
        for role, field in OUTPUTS.items():
            payload = dict(context=dict(run_id=role, session_id=role, task_id="probe", request_version=1,
                                        snapshot_id=SNAPSHOT_ID))
            if role == "requirement":
                payload["message"] = message
            else:
                payload["request"] = baseline["request"]
            if role in ("recommendation", "verification"):
                payload["insights"] = baseline["insights"]
            if role == "verification":
                payload["recommendation"] = baseline["recommendation"]
            response = api.post(f"/api/agents/{role}/runs?mode=dsh", json=payload)
            response.raise_for_status()
            result = response.json()
            details = result["data"]
            evidence = result.get("judgment")
            checks = dict(success=result["success"], identity=result["agent_name"] == role,
                          baseline=details == baseline[field],
                          decision=role == "requirement" or bool(evidence and evidence["action"] == "focus"))
            rows.append(dict(role=role, inputs=sorted(payload), field=field, digest=runner.digest(details),
                             judgment=evidence, usage=result["usage"], checks=checks))
        shared = group("dsh")
        for row in rows:
            row["checks"]["shared"] = runner.digest(shared[row["field"]]) == row["digest"]
            row["passed"] = all(row["checks"].values())
        return dict(provider="scripted-loopback", paid_calls=0, snapshot=SNAPSHOT_ID, message=message,
                    probes=rows, group=dict(status=shared["status"], verdict=shared["verification"]["verdict"],
                    top=shared["recommendation"]["ranking"][0]["business_id"],
                    shops=len(shared["insights"]["candidates"]), usage=shared["usage"],
                    decisions=[e["judgment"] for e in shared["events"] if e.get("judgment")]))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    report = run()
    with args.out.open("x", encoding="utf8") as out:
        json.dump(report, out, ensure_ascii=False, indent=2)
    print([(p["role"], p["checks"]) for p in report["probes"]])
    raise SystemExit(int(report["group"]["verdict"] != "PASS" or not all(p["passed"] for p in report["probes"])))
