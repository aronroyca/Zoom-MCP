"""Tool: search_meetings — fuzzy search across cloud recordings."""

from typing import Optional

from mcp.server.fastmcp import FastMCP

from zoom_mcp.utils import score_meeting, to_zoom_date
from zoom_mcp.zoom_client import ZoomClient


def register(mcp: FastMCP, zoom: ZoomClient) -> None:

    @mcp.tool()
    async def search_meetings(
        query: str,
        from_date: Optional[str] = None,
        to_date: Optional[str] = None,
        limit: int = 5,
    ) -> dict:
        """Search recorded Zoom meetings by topic or name.

        Performs fuzzy matching on meeting topics and returns ranked results
        with meeting IDs needed by the other tools. Call this first whenever
        you need to look up a specific meeting.

        Args:
            query: Topic or name to search for. Partial matches work (e.g.
                   "Q1 planning", "1:1 with Sarah", "sprint retro").
            from_date: Start of search window, YYYY-MM-DD (default: 30 days ago).
            to_date: End of search window, YYYY-MM-DD (default: today).
            limit: Maximum number of results to return (1–20, default 5).
        """
        from_date = from_date or to_zoom_date(None, default_days_ago=30)
        to_date = to_date or to_zoom_date(None, default_days_ago=0)
        limit = max(1, min(limit, 20))

        meetings = await zoom.get_paginated(
            "/users/me/recordings",
            result_key="meetings",
            params={"from": from_date, "to": to_date},
            max_items=300,
        )

        scored: list[tuple[int, dict]] = []
        for m in meetings:
            topic = m.get("topic", "")
            s = score_meeting(topic, query)
            if s > 0:
                file_types = {f.get("file_type") for f in m.get("recording_files", [])}
                scored.append((
                    s,
                    {
                        "meeting_id": str(m.get("id", "")),
                        "uuid": m.get("uuid", ""),
                        "topic": topic or "Untitled",
                        "start_time": m.get("start_time", ""),
                        "duration_min": m.get("duration", 0),
                        "host_email": m.get("host_email", ""),
                        "has_transcript": "TRANSCRIPT" in file_types,
                        "has_recording": bool(
                            file_types - {"TRANSCRIPT", "CHAT", "CC", "SUMMARY"}
                        ),
                    },
                ))

        scored.sort(key=lambda x: (x[0], x[1]["start_time"]), reverse=True)
        results = [item for _, item in scored[:limit]]

        return {
            "query": query,
            "date_range": {"from": from_date, "to": to_date},
            "total_scanned": len(meetings),
            "matches_found": len(scored),
            "results": results,
            "next_step": (
                "Use meeting_id from results with: get_meeting_brief, "
                "get_full_transcript, or extract_action_items"
            ),
        }
