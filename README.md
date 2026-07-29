# 2c8-mcp

MCP Server for the 2c8 MT backend REST API, built with [FastMCP](https://gofastmcp.com).

## Overview

This project exposes the documented read/query surface of the 2c8 MT backend REST API as a [Model Context Protocol (MCP)](https://modelcontextprotocol.io/) server. It is schema-driven: the server reads the backend OpenAPI document and lets MCP clients discover and call documented `GET` operations by `operationId`.

On top of that raw layer, the server now also exposes a business-oriented layer for process discovery and process interpretation, with an `IFS CLOUD` default repository.

## Available tools

| Tool | Description |
|------|-------------|
| `get_versions` | Returns the MT backend version information from `GET /api/v1/versions` |
| `test_api_connection` | Checks base URL resolution, OpenAPI availability and whether protected repository reads are authorized |
| `list_queryable_data_domains` | Groups documented `GET` operations by OpenAPI tag so clients can see which data domains are queryable |
| `list_api_operations` | Lists documented `GET` operations, optionally filtered by tag or free-text search |
| `describe_api_operation` | Returns the path, tags, summary and parameter metadata for a specific `operationId` |
| `call_api_get` | Executes any documented `GET` operation by `operationId` with supplied path and query parameters |
| `list_business_domains` | Lists the business domains and keywords used by the business-oriented process search |
| `find_business_processes` | Finds process models by free-text and/or business domain, defaulting to the `IFS CLOUD` repository |
| `get_business_process_overview` | Returns inputs, outputs, activities, notes and decisions for one process model |
| `get_business_process_flow` | Returns a readable ASCII flow plus simplified transitions for one process model |

## Queryable data

The server can expose the documented `GET` endpoints from tags such as:

- `Repositories`
- `Models`
- `Symbols`
- `Relations`
- `Vertices`
- `Edges`
- `Layers`
- `Languages`
- `Descriptions`
- `Documents`
- `Publications`
- `Snapshots`
- `Users`
- `Groups`
- `Settings`
- `Images`
- `Plugin data`

Use `list_queryable_data_domains` or `list_api_operations` to inspect the exact operation set your backend currently documents.

## Business-oriented API

If your repository models business processes, use the business-oriented tools instead of raw `operationId` calls.

- `list_business_domains` shows the supported domain vocabulary, such as `procurement`, `finance`, `warehouse`, `planning`, `customer-management`, `service-maintenance`, `quality`, and `manufacturing`.
- `find_business_processes` finds candidate process models in business terms.
- `get_business_process_overview` translates one model into business-facing inputs, activities and decisions.
- `get_business_process_flow` returns an ASCII-oriented process flow summary and simplified transitions.

Example:

```python
find_business_processes(query="supplier", domain="procurement")
get_business_process_overview(process="Create and Maintain Supplier for Purchase Part")
get_business_process_flow(process="Create and Maintain Supplier for Purchase Part")
```

## Configuration

Copy `.env.example` to `.env` and fill in your values:

```
TWO_C8_BASE_URL=https://doppelmayr.2c8.com   # Host URL; /mt-backend is appended automatically if missing
TWO_C8_API_KEY=                              # API key sent as x-api-key
```

Both values can also be supplied as plain environment variables. The local `.env` loader is tolerant of accidentally wrapped values (and now logs a warning when it joins a continuation line), but the API key should still be kept on one physical line whenever possible.

Optional tuning:

```
TWO_C8_OPENAPI_CACHE_TTL=3600   # Seconds before the cached OpenAPI schema is refetched; 0 disables expiry
```

## Running locally

```bash
pip install -e .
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
  -e TWO_C8_BASE_URL=https://doppelmayr.2c8.com \
  -e TWO_C8_API_KEY=<your-key> \
  2c8-mcp
```

### Run (SSE – HTTP transport)

```bash
docker run --rm -p 8000:8000 \
  -e TWO_C8_BASE_URL=https://doppelmayr.2c8.com \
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
        "-e", "TWO_C8_BASE_URL=https://doppelmayr.2c8.com",
        "-e", "TWO_C8_API_KEY=<your-key>",
        "2c8-mcp"
      ]
    }
  }
}
```

## Example workflow

1. Run `test_api_connection` to verify the backend root and credentials.
2. If you want business-facing process discovery, run `find_business_processes(query="supplier", domain="procurement")`.
3. Run `get_business_process_overview(process="Create and Maintain Supplier for Purchase Part")` to inspect the process as activities and decisions.
4. Run `get_business_process_flow(process="Create and Maintain Supplier for Purchase Part")` for a readable flow.
5. If you need raw API access, run `list_queryable_data_domains`, `list_api_operations`, and then `call_api_get(...)`.

## Notes

- The current wrapper intentionally focuses on documented `GET` operations so the MCP surface remains read-only and predictable.
- Protected endpoints require a valid `x-api-key`. If `test_api_connection` reports `401` for repository reads, verify the key value in `.env`.
- The business layer is currently process-centric and optimized for repositories such as `IFS CLOUD` that contain process models and related graph data.
