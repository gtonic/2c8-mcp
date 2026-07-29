# Base image
FROM python:3.12-slim

# Set working directory
WORKDIR /app

# Install dependencies first (layer caching). Keep in sync with pyproject.toml.
COPY pyproject.toml ./
RUN pip install --no-cache-dir "fastmcp>=2.0.0,<3" "httpx>=0.27.0,<1" "PyYAML>=6.0.1,<7"

# Copy application source
COPY server.py ./

# Environment variables (override at runtime)
ENV TWO_C8_BASE_URL=https://developer.2c8.com
ENV TWO_C8_API_KEY=""

# Expose the default SSE / streamable-HTTP port used by FastMCP
EXPOSE 8000

# Run the MCP server in stdio mode (default, used by MCP host applications)
CMD ["python", "server.py"]
