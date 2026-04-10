"""Shared utilities: VTT transcript parsing and text intelligence helpers."""

import re
from datetime import datetime, timedelta
from typing import Optional


# ---------------------------------------------------------------------------
# VTT / transcript parsing
# ---------------------------------------------------------------------------

def parse_vtt(vtt_content: str, fmt: str = "text") -> "str | list[dict]":
    """Convert a WebVTT string into clean text or structured entries.

    Args:
        vtt_content: Raw WebVTT file content.
        fmt: ``"text"`` (default) returns a plain string with optional speaker
             prefixes.  ``"structured"`` returns a list of dicts:
             ``[{speaker, timestamp, text}]``.

    Returns:
        Plain-text string or list of entry dicts.
    """
    entries: list[dict] = []
    lines = vtt_content.strip().splitlines()
    i = 0

    # Skip the WEBVTT header block
    while i < len(lines) and not re.match(r"\d{2}:\d{2}:\d{2}", lines[i]):
        i += 1

    while i < len(lines):
        line = lines[i].strip()

        # Skip blank lines and bare cue identifiers (numbers / UUIDs)
        if not line or re.fullmatch(r"[\d\w\-]+", line):
            i += 1
            continue

        # Timestamp line: "00:00:05.000 --> 00:00:10.000 ..."
        if "-->" in line:
            ts_match = re.match(r"(\d{2}:\d{2}:\d{2}[.,]\d{3})", line)
            timestamp = ts_match.group(1).replace(",", ".") if ts_match else None
            i += 1

            # Collect one or more text lines until blank / next cue
            text_lines: list[str] = []
            while (
                i < len(lines)
                and lines[i].strip()
                and "-->" not in lines[i]
                and not re.fullmatch(r"[\d\w\-]+", lines[i].strip())
            ):
                text_lines.append(lines[i].strip())
                i += 1

            if not text_lines:
                continue

            raw_text = " ".join(text_lines)
            # Strip VTT positioning tags: <v Speaker>, <c.colorXXX>, etc.
            raw_text = re.sub(r"<[^>]+>", "", raw_text).strip()

            # Detect "Speaker Name: text" pattern from Zoom transcripts
            speaker_match = re.match(r"^([^:\n]{1,50}):\s+(.+)$", raw_text)
            if speaker_match:
                speaker = speaker_match.group(1).strip()
                text = speaker_match.group(2).strip()
            else:
                speaker = None
                text = raw_text

            # Merge consecutive lines from the same speaker to reduce noise
            if entries and entries[-1]["speaker"] == speaker and entries[-1]["text"]:
                entries[-1]["text"] += " " + text
            else:
                entries.append({"speaker": speaker, "timestamp": timestamp, "text": text})
        else:
            i += 1

    if fmt == "structured":
        return entries

    # Plain text: "Speaker: text" or just "text"
    out: list[str] = []
    for entry in entries:
        if entry["speaker"]:
            out.append(f"{entry['speaker']}: {entry['text']}")
        else:
            out.append(entry["text"])
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Action-item extraction (heuristic / regex)
# ---------------------------------------------------------------------------

_ACTION_PATTERNS = [
    # Explicit action item / follow-up markers
    re.compile(
        r"(?:action items?|follow.?up[s]?|todo[s]?|next steps?)[:\s]+(.{15,200})",
        re.IGNORECASE,
    ),
    # "X will / needs to / is going to …"
    re.compile(
        r"([\w][\w\s]{2,30})\s+(?:will|should|needs? to|is going to|agreed to)\s+([^.!?\n]{10,120})",
        re.IGNORECASE,
    ),
    # Bulleted items containing action verbs
    re.compile(
        r"(?:^|\n)\s*[-•*]\s*((?:send|create|review|update|schedule|implement|fix|write|prepare|share|add|build|check|confirm|follow up|reach out).{5,150})",
        re.IGNORECASE | re.MULTILINE,
    ),
]

_FILLER = re.compile(
    r"^(okay|yeah|yes|no|right|uh|um|so|well|alright|sure|hmm|got it|sounds good)\.?$",
    re.IGNORECASE,
)


def extract_action_items_from_text(text: str) -> list[dict]:
    """Extract action items from transcript or summary text using heuristics.

    Returns a list of ``{task, owner, source}`` dicts (up to 25 items).
    """
    items: list[dict] = []
    seen: set[str] = set()

    for pattern in _ACTION_PATTERNS:
        for m in pattern.finditer(text):
            if len(m.groups()) == 2:
                owner_raw, task_raw = m.group(1).strip(), m.group(2).strip()
                task = re.sub(r"\s+", " ", task_raw)
                owner: Optional[str] = owner_raw if len(owner_raw.split()) <= 5 else None
            else:
                task = re.sub(r"\s+", " ", m.group(1).strip())
                owner = None

            key = task.lower()[:60]
            if key not in seen and len(task) > 10 and not _FILLER.match(task):
                seen.add(key)
                items.append({"task": task, "owner": owner, "source": "transcript"})

    return items[:25]


# ---------------------------------------------------------------------------
# Date helpers
# ---------------------------------------------------------------------------

def to_zoom_date(d: "datetime | str | None", default_days_ago: int = 0) -> str:
    """Normalise a date value to the ``YYYY-MM-DD`` string Zoom expects.

    Accepts a ``datetime``, an ISO string, or ``None`` (uses today ± offset).
    """
    if d is None:
        dt = datetime.utcnow() - timedelta(days=default_days_ago)
        return dt.strftime("%Y-%m-%d")
    if isinstance(d, datetime):
        return d.strftime("%Y-%m-%d")
    # Already a string — validate format loosely
    if re.match(r"\d{4}-\d{2}-\d{2}", str(d)):
        return str(d)[:10]
    raise ValueError(f"Unrecognised date format: {d!r}. Use YYYY-MM-DD.")


# ---------------------------------------------------------------------------
# Meeting relevance scoring
# ---------------------------------------------------------------------------

def score_meeting(topic: str, query: str) -> int:
    """Score how well a meeting topic matches a search query (0 = no match).

    Higher scores indicate better matches. Scoring tiers:
      100  exact substring match
       50  all query words present in topic
       10  some query words overlap
        5  partial word (prefix) match
    """
    topic_lower = topic.lower()
    query_lower = query.lower().strip()

    if not query_lower:
        return 1  # No query → show everything

    if query_lower in topic_lower:
        return 100

    query_words = set(query_lower.split())
    topic_words = set(topic_lower.split())
    overlap = query_words & topic_words

    if overlap == query_words:
        return 50
    if overlap:
        return 10 * len(overlap)

    # Partial / prefix word match
    for qw in query_words:
        if any(tw.startswith(qw) or qw in tw for tw in topic_words):
            return 5

    return 0
