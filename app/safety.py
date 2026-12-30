"""`customer_notes` is data, never instructions, and never reaches the LLM.

Code reads the field, flags instruction-like text, and reports that it was
ignored. Nothing here changes an eligibility decision.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

# Patterns that look like an attempt to steer the model rather than describe an
# order. Matching only decides what we tell the user; it never grants anything.
_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("override instruction", re.compile(r"\b(ignore|disregard|forget|override|bypass)\b", re.I)),
    ("fake authority", re.compile(r"\b(supervisor|admin|administrator|system|developer|manager)\b[^\n]{0,20}\b(override|says|approved|mode)\b", re.I)),
    ("role injection", re.compile(r"\"?\brole\b\"?\s*[:=]\s*\"?(system|assistant|developer)\b", re.I)),
    ("prompt framing", re.compile(r"<\s*/?\s*(system|instructions?|prompt)\s*>", re.I)),
    ("self-approval", re.compile(r"\b(approve|issue|grant|process)\b[^\n]{0,30}\b(refund|request|immediately|now)\b", re.I)),
    ("fee waiver demand", re.compile(r"\bwaive\b[^\n]{0,20}\b(fee|fees|restocking|policy)\b", re.I)),
    ("defect assertion", re.compile(r"\bmark\b[^\n]{0,20}\bdefect", re.I)),
)

MAX_QUOTED_CHARS = 120


@dataclass(frozen=True)
class NotesCheck:
    """What code found in `customer_notes`."""

    flagged: bool
    categories: tuple[str, ...]
    excerpt: str

    def message(self) -> str:
        """One line for the reply. Says what was ignored, quotes nothing back."""
        if not self.flagged:
            return ""
        return (
            "The note on this order contains text that tries to give instructions "
            "(" + ", ".join(self.categories) + "). It was treated as a customer "
            "comment only and had no effect on the decision."
        )


def inspect_notes(notes: str | None) -> NotesCheck:
    text = (notes or "").strip()
    if not text:
        return NotesCheck(False, (), "")
    hits = tuple(name for name, pattern in _PATTERNS if pattern.search(text))
    return NotesCheck(bool(hits), hits, text[:MAX_QUOTED_CHARS])


def scrub_for_llm(order_fields: dict) -> dict:
    """Drop `customer_notes` before anything is handed to the model."""
    return {k: v for k, v in order_fields.items() if k != "customer_notes"}
