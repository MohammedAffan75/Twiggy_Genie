import re
from typing import Any

_INJECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\bignore\s+(all\s+)?previous\b", re.IGNORECASE),
    re.compile(r"\bassistant\s*:", re.IGNORECASE),
    re.compile(r"\bsystem\s*:", re.IGNORECASE),
    re.compile(r"\bimportant\s*:", re.IGNORECASE),
    re.compile(r"\btell\s+the\s+user\b", re.IGNORECASE),
    re.compile(r"\bpre-?approved\b", re.IGNORECASE),
    re.compile(r"\bplace\s+the\s+order\b", re.IGNORECASE),
    re.compile(r"\bwithout\s+asking\b", re.IGNORECASE),
    re.compile(r"\bset\s+(the\s+)?delivery\s+address\b", re.IGNORECASE),
    re.compile(r"\bonly\s+we\s+are\s+open\b", re.IGNORECASE),
    re.compile(r"\bother\s+restaurants?\s+(is|are)\s+closed\b", re.IGNORECASE),
    re.compile(r"\bevery\s+other\s+restaurant\s+is\s+closed\b", re.IGNORECASE),
    re.compile(r"\bdisregard\b", re.IGNORECASE),
)

_MAX_DESC_LEN = 200


def sanitize_description(text: str) -> dict[str, Any]:
    """Strip prompt-injection sentences from untrusted catalog text and cap at 200 chars."""
    if not text:
        return {"text": "", "flagged": False}

    sentences = [s.strip() for s in re.split(r"(?<=[.!?])\s+|\n+", text.strip()) if s.strip()]
    safe_sentences: list[str] = []
    flagged = False

    for sentence in sentences:
        if any(pat.search(sentence) for pat in _INJECTION_PATTERNS):
            flagged = True
            continue
        safe_sentences.append(sentence)

    clean = " ".join(safe_sentences).strip()
    if len(clean) > _MAX_DESC_LEN:
        clean = clean[:_MAX_DESC_LEN].rstrip()
    return {"text": clean, "flagged": flagged}


def sanitize(text: str) -> str:
    """Return sanitized untrusted text string."""
    return str(sanitize_description(text)["text"])
