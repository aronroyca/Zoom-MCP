"""Tool: get_meeting_brief — rich structured brief combining AI summary + transcript."""

import asyncio
import re
from typing import Optional

from mcp.server.fastmcp import FastMCP

from zoom_mcp.utils import extract_action_items_from_text, parse_vtt
from zoom_mcp.zoom_client import ZoomClient


def register(mcp: FastMCP, zoom: ZoomClient) -> None:

    @mcp.tool()
    async def get_meeting_brief(meeting_id: str) -> dict:
        """Get a comprehensive structured brief for a recorded meeting.

        Fetches Zoom AI summary and transcript in parallel, then synthesises
        them into a single package containing: summary, decisions, action items,
        key quotes, and participant list. If the AI summary is unavailable the
        tool falls back to transcript-based extraction.

        Args:
            meeting_id: Zoom meeting ID (from search_meetings).
        """
        # Fetch recording metadata and AI summary concurrently
        recording_task = asyncio.create_task(
            zoom.get(f"/meetings/{meeting_id}/recordings")
        )
        summary_task = asyncio.create_task(_safe_get_summary(zoom, meeting_id))

        recording_data, summary_data = await asyncio.gather(
            recording_task, summary_task
        )

        transcript_text = await _fetch_transcript_text(zoom, recording_data)

        topic = recording_data.get("topic", "Untitled Meeting")
        start_time = recording_data.get("start_time", "")
        duration = recording_data.get("duration", 0)

        participants = _extract_participants(recording_data, transcript_text)
        summary_text, decisions, action_items = _extract_intelligence(
            summary_data, transcript_text, topic
        )
        key_quotes = _extract_key_quotes(transcript_text)

        return {
            "meeting_id": meeting_id,
            "topic": topic,
            "date": start_time,
            "duration_min": duration,
            "participants": participants,
            "summary": summary_text,
            "decisions": decisions,
            "action_items": action_items,
            "key_quotes": key_quotes,
            "ai_summary_available": summary_data is not None,
            "transcript_available": bool(transcript_text),
        }


# ---------------------------------------------------------------------------
# Private helpers
# ---------------------------------------------------------------------------

async def _safe_get_summary(zoom: ZoomClient, meeting_id: str) -> Optional[dict]:
    """Fetch AI meeting summary; return None if unavailable (404, disabled, etc.)."""
    try:
        data = await zoom.get(f"/meetings/{meeting_id}/meeting_summary")
        # Empty or placeholder response
        if not data or not (
            data.get("summary_overview")
            or data.get("summary_details")
            or data.get("next_steps")
        ):
            return None
        return data
    except Exception:
        return None


async def _fetch_transcript_text(zoom: ZoomClient, recording_data: dict) -> str:
    """Find the TRANSCRIPT recording file and download it as plain text."""
    files = recording_data.get("recording_files", [])
    transcript_file = next(
        (
            f
            for f in files
            if f.get("file_type") == "TRANSCRIPT" and f.get("status") == "completed"
        ),
        None,
    )
    if not transcript_file:
        return ""
    try:
        vtt = await zoom.download_text(transcript_file["download_url"])
        return parse_vtt(vtt, fmt="text")
    except Exception:
        return ""


def _extract_intelligence(
    summary_data: Optional[dict],
    transcript_text: str,
    topic: str,
) -> tuple[str, list[str], list[dict]]:
    """Return (summary_text, decisions, action_items) from available sources."""
    decisions: list[str] = []
    action_items: list[dict] = []
    summary_text = ""

    if summary_data:
        summary_text = summary_data.get("summary_overview", "")

        for detail in summary_data.get("summary_details", []):
            title = detail.get("summary_title", "").lower()
            content = detail.get("summary_details", "")
            if any(kw in title for kw in ("decision", "agreed", "resolved", "conclusion")):
                if content:
                    decisions.append(content)

        for step in summary_data.get("next_steps", []):
            if isinstance(step, str) and step.strip():
                action_items.append(
                    {"task": step.strip(), "owner": None, "source": "ai_summary"}
                )

    # Fall back to transcript-based extraction when AI data is sparse
    if not action_items and transcript_text:
        action_items = extract_action_items_from_text(transcript_text)

    if not summary_text:
        if transcript_text:
            wc = len(transcript_text.split())
            summary_text = (
                f"AI summary not available. Transcript ({wc:,} words) is included — "
                "use get_full_transcript for the complete verbatim text."
            )
        else:
            summary_text = f"No AI summary or transcript available for '{topic}'."

    return summary_text, decisions, action_items


def _extract_participants(recording_data: dict, transcript_text: str) -> list[str]:
    """Collect unique participant names from transcript speaker labels."""
    participants: set[str] = set()

    if transcript_text:
        for match in re.finditer(r"^([^:\n]{2,50}):", transcript_text, re.MULTILINE):
            name = match.group(1).strip()
            # Filter out URL-like strings or overly long tokens
            if name and len(name.split()) <= 5 and not name.startswith("http"):
                participants.add(name)

    return sorted(participants)[:30]


_FILLER_RE = re.compile(
    r"^(okay|yeah|yes|no|right|uh|um|so|well|alright|sure|hmm|got it|sounds good)[.,!]?$",
    re.IGNORECASE,
)


def _extract_key_quotes(transcript_text: str, max_quotes: int = 5) -> list[str]:
    """Pick a handful of substantive sentences from the transcript."""
    if not transcript_text:
        return []

    sentences = re.split(r"(?<=[.!?])\s+", transcript_text)
    quotes: list[str] = []
    for s in sentences:
        # Strip speaker prefix for length check
        text = re.sub(r"^[^:]+:\s+", "", s).strip()
        if len(text) >= 60 and not _FILLER_RE.match(text):
            quotes.append(s.strip())
        if len(quotes) >= max_quotes:
            break
    return quotes
