"""Classify actionable jobs, including failures saved by older releases."""

import re
from pathlib import Path


LOCAL_FAILURES = ("retry", "recoverable_failure", "permanent_failure")
WEBP_EXIF = "WebP has a malformed EXIF header"
SOURCE_CHANGED = "Source contents changed without a new file revision; restore the original or save the replacement again."
SOURCE_UNAVAILABLE = "Source file is missing or unreadable; restore access and recheck."
_REASONS = {
    "ambiguous": "Telegram delivery could not be confirmed",
    "source": "Source file needs to be restored or checked",
    "exif": WEBP_EXIF,
    "media": "Media could not be validated",
    "limit": "File exceeds the upload limit",
    "telegram": "Telegram rejected the upload or needs a connection",
    "processing": "Processing failed and needs review",
}


def is_webp_exif(path: str, error: str) -> bool:
    if Path(path).suffix.lower() != ".webp":
        return False
    if error == WEBP_EXIF:
        return True
    diagnostic = re.search(r"ffprobe (?:reported errors|failed \(exit \d+\)): (.+)", error, re.DOTALL)
    return bool(diagnostic and all(
        re.fullmatch(
            r"\[webp @ [^\]\n]+\] invalid TIFF header in Exif data"
            r"(?:\.|: Invalid data found when processing input)?",
            line.strip(), re.IGNORECASE,
        )
        for line in diagnostic[1].splitlines()
    ))


def issue_cause(path: str, state: str, error: str | None) -> str | None:
    if state == "ambiguous":
        return "ambiguous"
    if state not in LOCAL_FAILURES or not error:
        return None
    if is_webp_exif(path, error):
        return "exif"
    detail = error.casefold()
    if detail.startswith("source") or detail.startswith("cannot read"):
        return "source"
    if "upload limit" in detail:
        return "limit"
    if detail.startswith(("could not probe", "could not read an image", "strict decode", "unsupported or invalid")):
        return "media"
    if detail.startswith("telegram."):
        return "telegram"
    return "processing" if state != "retry" else None


def issue_reason(cause: str) -> str:
    return _REASONS[cause]
