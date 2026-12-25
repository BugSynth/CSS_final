"""Replay the day-six normal path. External billing requires an explicit --live flag."""
import argparse
import json
import os

from fastapi.testclient import TestClient

from backend.app.main import create_app

MESSAGE = "上海两人聚餐，甲喜欢本帮菜，乙喜欢安静，人均最多80元。"


def check(mode):
    with TestClient(create_app()) as client:
        response = client.post("/api/sessions", json={"mode": mode, "message": MESSAGE})
        response.raise_for_status()
        view = response.json()
        root = "/api/runs/" + view["run_id"]
        events = client.get(root + "/events").json()["events"]
        calls = [e["action"] for e in events if e["trigger"] == "dsh/tool/call"]
        print(json.dumps(dict(run=view["run_id"], session=view["session_id"], status=view["status"],
                              mode=mode, events=len(events), tasks=len(view["completed_tasks"]),
                              request_headers=sum(e["trigger"] == "dsh/request/header" for e in events),
                              calls=calls, stop=view["stop_reason"],
                              failures=[e["trigger"] for e in events if e["status"] == "failed"])))
        if view["status"] != "completed" or len(view["completed_tasks"]) != 4 or events != view["events"]:
            raise RuntimeError("Incomplete business run")
        if mode == "dsh" and calls != ["search_restaurants", "analyze_reviews",
                                       "score_restaurants", "verify_recommendation"]:
            raise RuntimeError("Unexpected business tools")
        ranking = view["recommendation"]["ranking"]
        first = ranking[0]
        result = client.get(root + "/evidence/" + first["business_id"])
        result.raise_for_status()
        detail = result.json()
        if not any(r["cited"] for r in detail["reviews"]) or detail["task_ids"] != view["completed_tasks"]:
            raise RuntimeError("No linked review or task")
        print(json.dumps(dict(verdict=view["verification"]["verdict"], ranked=len(ranking),
                              pending=len(view["recommendation"]["pending"]),
                              first=first["business_id"], reviews=len(detail["reviews"]),
                              cited=sum(r["cited"] for r in detail["reviews"]))))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--live", action="store_true", help="Call the paid DeepSeek API for one group run")
    args = parser.parse_args()
    if args.live:
        os.environ["ENABLE_DSH"] = "1"
    check("dsh" if args.live else "local")
