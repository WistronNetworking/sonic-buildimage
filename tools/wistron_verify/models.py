"""Shared result data models for Wistron SONiC verification."""

from dataclasses import dataclass, field
from typing import Any

STATUS_ORDER = {"PASS": 0, "SKIP": 1, "WARN": 2, "FAIL": 3}


@dataclass
class CheckResult:
    """Structured outcome from a single verification check or parser."""

    name: str
    status: str  # PASS, WARN, FAIL, SKIP
    summary: str
    details: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        """Return a JSON-serializable dictionary representation."""
        return {
            "name": self.name,
            "status": self.status,
            "summary": self.summary,
            "details": self.details,
        }


def worst_status(results: list[CheckResult]) -> str:
    """Return the highest-severity status across a list of CheckResult items."""
    if not results:
        return "PASS"
    return max(
        (r.status for r in results),
        key=lambda s: STATUS_ORDER.get(s, 3),
    )
