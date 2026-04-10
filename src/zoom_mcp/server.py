"""Zoom MCP server entry point.

Starts a FastMCP server with streamable-HTTP transport (suitable for remote
deployment on GCP Cloud Run, Railway, Fly.io, etc.).

Run:
    zoom-mcp            (via installed script)
    python -m zoom_mcp  (from repo root with PYTHONPATH=src)
"""

import os

from dotenv import load_dotenv
from mcp.server.fastmcp import FastMCP

from zoom_mcp.auth import create_oauth_manager
from zoom_mcp.zoom_client import ZoomClient
from zoom_mcp.tools import meetings, briefs, transcripts, actions, content_search

load_dotenv()

# ---------------------------------------------------------------------------
# Build shared infrastructure
# ---------------------------------------------------------------------------

_oauth = create_oauth_manager()
_zoom = ZoomClient(_oauth)

# ---------------------------------------------------------------------------
# Build MCP server and register all tools
# ---------------------------------------------------------------------------

mcp = FastMCP(
    "zoom-mcp",
    instructions=(
        "This server gives you intelligent access to Zoom cloud recordings. "
        "Typical workflow: call search_meetings first to find a meeting ID, "
        "then call get_meeting_brief for a structured summary, "
        "get_full_transcript for the verbatim text, "
        "extract_action_items for follow-ups across a date range, or "
        "search_meeting_content to find where a topic was discussed."
    ),
)

meetings.register(mcp, _zoom)
briefs.register(mcp, _zoom)
transcripts.register(mcp, _zoom)
actions.register(mcp, _zoom)
content_search.register(mcp, _zoom)


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main() -> None:
    port = int(os.environ.get("PORT", "8080"))
    mcp.run(transport="streamable-http", port=port)


if __name__ == "__main__":
    main()
