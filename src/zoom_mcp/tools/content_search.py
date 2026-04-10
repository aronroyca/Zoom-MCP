"""Tool: search_meeting_content — full-text search across meeting transcripts."""

import asyncio
import re
from typing import Optional

from mcp.server.fastmcp import FastMCP

from zoom_mcp.utils import parse_vtt, to_zoom_date
from zoom_mcp.zoom_client import ZoomClient

_CONCURRENCY = 5
_CONTEXT_SENTENCES = 2  # sentences of surrounding context to include


def register(mcp: FastMCP, zoom: ZoomClient) -> None:

    @mcp.tool()
    async def search_meeting_content(
        query: str,
        from_date: Optional[str] = None,
        to_date: Optional[str] = None,
        limit_meetings: int = 10,
    ) -> dict:
        """Search across multiple meetings' transcripts for a topic or phrase.

        Fetches and indexes transcripts from recent meetings, then returns
        ranked excerpts with speaker and meeting context. Useful for questions
        like "what has the team discussed about the rebrand?" or "when did we
        last talk about the API migration?".

        Args:
            query: Topic, phrase, or keyword to search for.
            from_date: Start of search window, YYYY-MM-DD (default: 30 days ago).
            to_date: End of search window, YYYY-MM-DD (default: today).
            limit_meetings: Max number of meetings to search (1–25, default 10).
        """
        from_date = from_date or to_zoom_date(None, default_days_ago=30)
        to_date = to_date or to_zoom_date(None, default_days_ago=0)
        limit_meetings = max(1, min(limit_meetings, 25))

        raw_meetings = await zoom.get_paginated(
            "/users/me/recordings",
            result_key="meetings",
            params={"from": from_date, "to": to_date},
            max_items=limit_meetings,
        )

        # Only consider meetings that have a completed transcript
        candidates = []
        for m in raw_meetings[:limit_meetings]:
            files = m.get("recording_files", [])
            tf = next(
                (
                    f
                    for f in files
                    if f.get("file_type") == "TRANSCRIPT" and f.get("status") == "completed"
                ),
                None,
            )
            if tf:
                candidates.append(
                    {
                        "meeting_id": str(m["id"]),
                        "topic": m.get("topic", "Untitled"),
                        "start_time": m.get("start_time", ""),
                        "download_url": tf["download_url"],
                    }
                )

        # Fetch transcripts concurrently
        semaphore = asyncio.Semaphore(_CONCURRENCY)
        tasks = [
            asyncio.create_task(_search_transcript(zoom, semaphore, m, query))
            for m in candidates
        ]
        per_meeting = await asyncio.gather(*tasks)

        # Flatten and rank by hit count (most mentions first)
        all_hits: list[dict] = []
        for result in per_meeting:
            if result:
                all_hits.extend(result)

        all_hits.sort(key=lambda h: h.get("_score", 0), reverse=True)

        # Strip internal scoring key before returning
        clean_hits = [{k: v for k, v in h.items() if k != "_score"} for h in all_hits]

        return {
            "query": query,
            "date_range": {"from": from_date, "to": to_date},
            "meetings_with_transcripts": len(candidates),
            "meetings_searched": len([r for r in per_meeting if r is not None]),
            "total_matches": len(clean_hits),
            "results": clean_hits,
        }


async def _search_transcript(
    zoom: ZoomClient,
    semaphore: asyncio.Semaphore,
    meeting: dict,
    query: str,
) -> Optional[list[dict]]:
    """Download and search one transcript for the query string."""
    async with semaphore:
        try:
            vtt = await zoom.download_text(meeting["download_url"])
        except Exception:
            return None

        entries = parse_vtt(vtt, fmt="structured")
        if not isinstance(entries, list):
            return None

        query_lower = query.lower()
        query_words = set(query_lower.split())
        hits: list[dict] = []

        for idx, entry in enumerate(entries):
            text = entry.get("text", "")
            text_lower = text.lower()

            # Score: exact phrase > all words present > some words present
            if query_lower in text_lower:
                score = 100
            else:
                found_words = sum(1 for w in query_words if w in text_lower)
                if found_words == 0:
                    continue
                score = found_words * 10

            # Build context window (previous + current + next sentence)
            context_parts: list[str] = []
            start = max(0, idx - _CONTEXT_SENTENCES)
            end = min(len(entries), idx + _CONTEXT_SENTENCES + 1)
            for ctx_entry in entries[start:end]:
                ctx_text = ctx_entry.get("text", "")
                ctx_speaker = ctx_entry.get("speaker")
                if ctx_speaker:
                    context_parts.append(f"{ctx_speaker}: {ctx_text}")
                else:
                    context_parts.append(ctx_text)

            hits.append({
                "meeting_id": meeting["meeting_id"],
                "meeting_topic": meeting["topic"],
                "meeting_date": meeting["start_time"],
                "speaker": entry.get("speaker"),
                "timestamp": entry.get("timestamp"),
                "excerpt": text,
                "context": " | ".join(context_parts),
                "_score": score,
            })

        return hits if hits else None
