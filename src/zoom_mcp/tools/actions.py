"""Tool: extract_action_items — aggregate action items across one or many meetings."""

import asyncio
from typing import Optional

from mcp.server.fastmcp import FastMCP

from zoom_mcp.utils import extract_action_items_from_text, parse_vtt, to_zoom_date
from zoom_mcp.zoom_client import ZoomAPIError, ZoomClient

# Maximum number of meetings to process concurrently
_CONCURRENCY = 5


def register(mcp: FastMCP, zoom: ZoomClient) -> None:

    @mcp.tool()
    async def extract_action_items(
        from_date: Optional[str] = None,
        to_date: Optional[str] = None,
        meeting_id: Optional[str] = None,
        owner_filter: Optional[str] = None,
    ) -> dict:
        """Extract action items from one or more recorded meetings.

        Uses Zoom AI summaries as the fast path (low latency). Falls back to
        transcript-based heuristic extraction for meetings without AI summaries.
        Can aggregate across a date range or focus on a single meeting.

        Args:
            from_date: Start of date range, YYYY-MM-DD (default: 7 days ago).
                       Ignored when meeting_id is provided.
            to_date: End of date range, YYYY-MM-DD (default: today).
                     Ignored when meeting_id is provided.
            meeting_id: Limit extraction to a single meeting.
            owner_filter: Filter results to action items mentioning this name
                          (case-insensitive substring match).
        """
        if meeting_id:
            meetings_to_process = [{"id": meeting_id, "topic": "", "start_time": ""}]
        else:
            from_date = from_date or to_zoom_date(None, default_days_ago=7)
            to_date = to_date or to_zoom_date(None, default_days_ago=0)

            raw_meetings = await zoom.get_paginated(
                "/users/me/recordings",
                result_key="meetings",
                params={"from": from_date, "to": to_date},
                max_items=100,
            )
            meetings_to_process = [
                {
                    "id": str(m["id"]),
                    "topic": m.get("topic", "Untitled"),
                    "start_time": m.get("start_time", ""),
                    "recording_files": m.get("recording_files", []),
                }
                for m in raw_meetings
            ]

        # Process meetings with bounded concurrency
        semaphore = asyncio.Semaphore(_CONCURRENCY)
        tasks = [
            asyncio.create_task(_process_meeting(zoom, semaphore, m))
            for m in meetings_to_process
        ]
        results = await asyncio.gather(*tasks)

        # Flatten and optionally filter by owner
        all_items: list[dict] = []
        for meeting_result in results:
            if meeting_result is None:
                continue
            for item in meeting_result["action_items"]:
                enriched = {
                    **item,
                    "meeting_topic": meeting_result["topic"],
                    "meeting_date": meeting_result["date"],
                    "meeting_id": meeting_result["meeting_id"],
                }
                if owner_filter:
                    owner = (enriched.get("owner") or "").lower()
                    task_text = enriched.get("task", "").lower()
                    if owner_filter.lower() not in owner and owner_filter.lower() not in task_text:
                        continue
                all_items.append(enriched)

        return {
            "meetings_scanned": len([r for r in results if r is not None]),
            "meetings_failed": len([r for r in results if r is None]),
            "owner_filter": owner_filter,
            "action_items_found": len(all_items),
            "action_items": all_items,
        }


async def _process_meeting(
    zoom: ZoomClient,
    semaphore: asyncio.Semaphore,
    meeting: dict,
) -> Optional[dict]:
    """Fetch and extract action items for a single meeting."""
    async with semaphore:
        meeting_id = str(meeting["id"])
        topic = meeting.get("topic", "")
        start_time = meeting.get("start_time", "")

        # Fast path: try AI summary first
        try:
            summary = await zoom.get(f"/meetings/{meeting_id}/meeting_summary")
            next_steps = summary.get("next_steps", [])
            if next_steps:
                items = [
                    {"task": s.strip(), "owner": None, "source": "ai_summary"}
                    for s in next_steps
                    if isinstance(s, str) and s.strip()
                ]
                return {
                    "meeting_id": meeting_id,
                    "topic": topic or summary.get("meeting_topic", "Untitled"),
                    "date": start_time or summary.get("meeting_start_time", ""),
                    "action_items": items,
                }
        except ZoomAPIError:
            pass

        # Slow path: download transcript and parse heuristically
        try:
            recording_data = await zoom.get(f"/meetings/{meeting_id}/recordings")
            topic = topic or recording_data.get("topic", "Untitled")
            start_time = start_time or recording_data.get("start_time", "")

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
                return {
                    "meeting_id": meeting_id,
                    "topic": topic,
                    "date": start_time,
                    "action_items": [],
                }

            vtt = await zoom.download_text(transcript_file["download_url"])
            text = parse_vtt(vtt, fmt="text")
            items = extract_action_items_from_text(text)
            return {
                "meeting_id": meeting_id,
                "topic": topic,
                "date": start_time,
                "action_items": items,
            }

        except Exception:
            return None
