"""Per-request live facts. Never publish a model frame, prompt, review or draft."""
from contextvars import ContextVar

sink = ContextVar("run_progress", default=None)


def emit(phase, **fields):
    send = sink.get()
    if send is not None:
        send(dict(phase=phase, **fields))


def finish_step(view, event):
    if sink.get() is None:
        return
    counts = {}
    if event.sender == "requirement":
        counts = {"members": len(view.request.members)}
    elif event.sender == "restaurant" and view.insights:
        counts = {"shops": len(view.insights.candidates), "evidence": len(view.insights.evidence)}
    elif event.sender == "verification" and view.verification:
        counts = {"verdict": view.verification.verdict, "issues": len(view.verification.issues)}
    emit("finish", action=event.action, rejected=event.disposition == "rejected",
         usage=view.usage.attempts[-1].model_dump(), **counts)
