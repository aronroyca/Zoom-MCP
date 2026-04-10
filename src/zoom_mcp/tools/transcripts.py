"""Tool: get_full_transcript — verbatim transcript with speaker labels."""

from mcp.server.fastmcp import FastMCP

from zoom_mcp.utils import parse_vtt
from zoom_mcp.zoom_client import ZoomClient


def register(mcp: FastMCP, zoom: ZoomClient) -> None:

    @mcp.tool()
    async def get_full_transcript(
        meeting_id: str,
        fmt: str = "text",
    ) -> dict:
        """Get the full verbatim transcript for a recorded meeting.

        Returns the complete, cleaned transcript with speaker labels where
        available. Use this when you need exact quotes, want to search for
        specific statements, or need to do your own summarisation.

        Note: Zoom transcripts can take up to 24 hours to process after a
        meeting ends.

        Args:
            meeting_id: Zoom meeting ID (from search_meetings).
            fmt: Output format — ``"text"`` (default, plain string with speaker
                 prefixes) or ``"structured"`` (list of
                 ``{speaker, timestamp, text}`` objects).
        """
        recording_data = await zoom.get(f"/meetings/{meeting_id}/recordings")

        topic = recording_data.get("topic", "Untitled Meeting")
        start_time = recording_data.get("start_time", "")
        duration = recording_data.get("duration", 0)

        files = recording_data.get("recording_files", [])
        transcript_file = next(
            (f for f in files if f.get("file_type") == "TRANSCRIPT"),
            None,
        )

        if not transcript_file:
            return {
                "meeting_id": meeting_id,
                "topic": topic,
                "date": start_time,
                "error": (
                    "No transcript file found. Auto-transcription may be disabled in "
                    "your Zoom account settings, or this recording pre-dates transcription."
                ),
                "transcript": None,
            }

        status = transcript_file.get("status", "unknown")
        if status != "completed":
            return {
                "meeting_id": meeting_id,
                "topic": topic,
                "date": start_time,
                "error": (
                    f"Transcript is still processing (status: {status!r}). "
                    "Zoom transcripts typically take up to 24 hours after the meeting ends."
                ),
                "transcript": None,
            }

        vtt_content = await zoom.download_text(transcript_file["download_url"])
        parsed = parse_vtt(vtt_content, fmt=fmt)

        if fmt == "structured":
            word_count = sum(len(e["text"].split()) for e in parsed)
            return {
                "meeting_id": meeting_id,
                "topic": topic,
                "date": start_time,
                "duration_min": duration,
                "format": "structured",
                "word_count": word_count,
                "entries": parsed,
            }

        # Plain text
        word_count = len(parsed.split())
        return {
            "meeting_id": meeting_id,
            "topic": topic,
            "date": start_time,
            "duration_min": duration,
            "format": "text",
            "word_count": word_count,
            "transcript": parsed,
        }
