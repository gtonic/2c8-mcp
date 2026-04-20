"""2c8 MCP Server - wraps the 2c8 REST API using FastMCP."""

import os

import httpx
from fastmcp import FastMCP

TWO_C8_BASE_URL = os.environ.get("TWO_C8_BASE_URL", "https://developer.2c8.com")
TWO_C8_API_KEY = os.environ.get("TWO_C8_API_KEY", "")

mcp = FastMCP(
    name="2c8 MCP Server",
    instructions=(
        "This MCP server exposes tools for interacting with the 2c8 API "
        "(https://developer.2c8.com). Use the available tools to query "
        "2c8 workspace information and metadata."
    ),
)


def _build_headers() -> dict[str, str]:
    """Build HTTP headers for 2c8 API requests."""
    headers: dict[str, str] = {"Accept": "application/json"}
    if TWO_C8_API_KEY:
        headers["Authorization"] = f"Bearer {TWO_C8_API_KEY}"
    return headers


@mcp.tool
async def get_versions() -> dict:
    """Retrieve the available API versions from the 2c8 service.

    Returns version information reported by the 2c8 backend, including
    the current server version and any supported API versions.
    """
    url = f"{TWO_C8_BASE_URL.rstrip('/')}/api/v1/versions"
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.get(url, headers=_build_headers())
        response.raise_for_status()
        return response.json()


if __name__ == "__main__":
    mcp.run()
