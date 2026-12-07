"""Structured diagnoses shared by the queue and recovery UI."""
from contextvars import ContextVar

from tgupsend.core.i18n import DIAGNOSES_TEXT, get_diagnoses

operation_context: ContextVar[str | None] = ContextVar("operation_id", default=None)

DIAGNOSES = DIAGNOSES_TEXT["pt_BR"]


def recovery_options(state: str, stage: str, category: str, encoding: str, committed_parts: int) -> tuple[str, ...]:
    if state == "ambiguous":
        return ("reconcile",)
    if state not in {"retry", "recoverable_failure", "permanent_failure"}:
        return ()
    if committed_parts:
        return ("retry",) if encoding == "staged" else ()
    if stage == "scan":
        return ("retry", "ignore")
    actions = ["retry", "ignore"]
    if encoding != "direct" and (stage == "encoding" or category == "staging"):
        actions.append("reencode")
    if stage in {"validation", "encoding"} or category == "staging":
        actions.append("reprocess")
    return tuple(actions)
