"""Title and location filtering.

All matching is case-insensitive and whole-word, so short terms such as IAM or
SOC never match inside other words (for example "Liam" or "Williams").
"""
import re


def _phrase_regex(phrase: str) -> re.Pattern:
    """Compile a phrase into a whole-word regex.

    Spaces match any run of spaces or hyphens ("Cyber Security" also matches
    "Cyber-Security"). The words "and" and "&" are interchangeable.
    """
    parts = []
    for tok in phrase.strip().split():
        if tok.lower() in ("and", "&"):
            parts.append(r"(?:and|&)")
        else:
            parts.append(re.escape(tok))
    body = r"[\s\-]+".join(parts)
    return re.compile(rf"(?<![A-Za-z0-9]){body}(?![A-Za-z0-9])", re.IGNORECASE)


def _compile(phrases):
    return [_phrase_regex(p) for p in phrases]


class JobFilter:
    def __init__(self, settings: dict):
        self.tier_a = _compile(settings.get("tier_a", []))
        self.tier_b = _compile(settings.get("tier_b", []))
        self.exclude = _compile(settings.get("exclude", []))
        self.locations = [loc.lower() for loc in settings.get("locations", [])]

    def is_ireland(self, location: str) -> bool:
        loc = (location or "").lower()
        return any(re.search(rf"\b{re.escape(w)}\b", loc) for w in self.locations)

    def classify(self, title: str):
        """Return 'A', 'B' or None for a job title."""
        t = title or ""
        if any(rx.search(t) for rx in self.exclude):
            return None
        if any(rx.search(t) for rx in self.tier_a):
            return "A"
        if any(rx.search(t) for rx in self.tier_b):
            return "B"
        return None

    def match(self, title: str, location: str):
        """Return the tier for an Ireland-based job whose title matches, else None."""
        if not self.is_ireland(location):
            return None
        return self.classify(title)


# Shift-work hint, used only to tag alerts.
_SHIFT = re.compile(r"\b(shift|rota|24\s*/\s*7|24x7|follow[- ]the[- ]sun|on[- ]call)\b", re.I)


def looks_like_shift_role(title: str) -> bool:
    return bool(_SHIFT.search(title or ""))
