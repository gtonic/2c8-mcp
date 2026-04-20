# 2c8-mcp

MCP Server for the [2c8 API](https://developer.2c8.com), built with [FastMCP](https://gofastmcp.com).

## Overview

This project exposes the 2c8 REST API as a [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) server, allowing LLM clients (e.g. Claude Desktop, Cursor, Continue) to interact with 2c8 workspaces directly from a conversation.

## Available tools

| Tool | Description |
|------|-------------|
| `get_versions` | Returns the API version information from the 2c8 backend (`GET /api/v1/versions`) |

## Configuration

Copy `.env.example` to `.env` and fill in your values:

```
TWO_C8_BASE_URL=https://developer.2c8.com   # URL of your 2c8 backend
TWO_C8_API_KEY=                              # API key (leave empty if not required)
```

Both values can also be supplied as plain environment variables.

## Running locally

```bash
pip install fastmcp httpx
python server.py
```

By default the server starts in **stdio** mode (used by MCP host applications).  
To run in **SSE** mode for HTTP-based clients, set the transport via `fastmcp`:

```bash
fastmcp run server.py --transport sse --host 0.0.0.0 --port 8000
```

## Running with Docker

### Build

```bash
docker build -t 2c8-mcp .
```

### Run (stdio – for use with an MCP host)

```bash
docker run --rm -i \
  -e TWO_C8_BASE_URL=https://developer.2c8.com \
  -e TWO_C8_API_KEY=<your-key> \
  2c8-mcp
```

### Run (SSE – HTTP transport)

```bash
docker run --rm -p 8000:8000 \
  -e TWO_C8_BASE_URL=https://developer.2c8.com \
  -e TWO_C8_API_KEY=<your-key> \
  2c8-mcp \
  fastmcp run server.py --transport sse --host 0.0.0.0 --port 8000
```

## MCP client configuration example (Claude Desktop)

```json
{
  "mcpServers": {
    "2c8": {
      "command": "docker",
      "args": [
        "run", "--rm", "-i",
        "-e", "TWO_C8_BASE_URL=https://developer.2c8.com",
        "-e", "TWO_C8_API_KEY=<your-key>",
        "2c8-mcp"
      ]
    }
  }
}
```
