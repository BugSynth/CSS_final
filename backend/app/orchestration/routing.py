"""Minimal external routing decisions shared by the probe and the session API."""

from backend.app.schemas.contracts import GroupRequest, VerificationReport


def after_request(request: GroupRequest) -> str:
    if request.required_inputs() or request.pending_questions:
        return "ask_user"
    return "restaurant"


def after_verification(report: VerificationReport) -> str:
    if report.verdict == "PASS":
        return "complete"
    for issue in report.issues:
        if issue.repair_role:
            return issue.repair_role
    return "unresolved"


def after_tool_failure(attempt: int) -> str:
    return "retry" if attempt < 2 else "unresolved"
