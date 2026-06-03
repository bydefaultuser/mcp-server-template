# mcp-server-template

> Production-ready template for building [Model Context Protocol](https://modelcontextprotocol.io/) servers with FastAPI.

MCP lets LLM clients (Claude Desktop, Cursor, custom agents) call your server's tools at runtime — think of it as a standardised plugin system for AI. This template gives you a working server in minutes, with both HTTP and SSE transports, type-safe tool definitions, and a Docker-ready setup.

```
┌─────────────────┐        MCP (HTTP or SSE)        ┌──────────────────┐
│  LLM Client     │ ──────────────────────────────► │  This Server     │
│  (Claude, etc.) │ ◄────────────────────────────── │  (FastAPI + you) │
└─────────────────┘                                  └──────────────────┘
```

## Features

- **Dual transport** — standard HTTP request/response (`POST /mcp`) and SSE streaming (`GET /sse`)
- **Type-safe tools** — Pydantic models for inputs and outputs; schema is auto-serialised for the client
- **Built-in tools** — `echo`, `fetch_url`, `system_info` as working examples to build from
- **Retry logic** — tenacity-powered retries on outbound HTTP calls
- **Docker Compose** — one command to run locally or deploy to ECS/Cloud Run
- **Health endpoint** — `/health` for load-balancer probes

## Quick Start

```bash
# 1. Clone and install
git clone https://github.com/bydefaultuser/mcp-server-template
cd mcp-server-template
pip install -r requirements.txt

# 2. Run the server
python server.py
# → http://localhost:8000

# 3. Or with Docker
docker compose up
```

## Adding a Tool

Open `server.py` and do three things:

**1. Declare the tool:**
```python
Tool(
    name="my_tool",
    description="What it does, written for the LLM to understand.",
    inputSchema=ToolInputSchema(
        properties={
            "query": {"type": "string", "description": "Search query"},
        },
        required=["query"],
    ),
)
```

**2. Implement it in `call_tool`:**
```python
if name == "my_tool":
    query = arguments["query"]
    result = await do_the_thing(query)
    return {"type": "text", "text": result}
```

**3. Done.** The tool is automatically listed and callable.

## API Reference

| Method | Path | Description |
|--------|------|-------------|
| `GET`  | `/health` | Liveness check |
| `POST` | `/mcp` | HTTP transport — send a JSON-RPC request, get a response |
| `GET`  | `/sse` | SSE transport — receive events over a persistent connection |
| `POST` | `/sse/{session_id}/message` | SSE transport — send a message for a connected session |

### Example: list tools

```bash
curl -s -X POST http://localhost:8000/mcp \
  -H "Content-Type: application/json" \
  -d '{"jsonrpc":"2.0","id":1,"method":"tools/list","params":{}}' | jq .
```

### Example: call a tool

```bash
curl -s -X POST http://localhost:8000/mcp \
  -H "Content-Type: application/json" \
  -d '{
    "jsonrpc": "2.0",
    "id": 2,
    "method": "tools/call",
    "params": {"name": "echo", "arguments": {"message": "hello"}}
  }' | jq .
```

## Connecting to Claude Desktop

Add this to your `claude_desktop_config.json`:

```json
{
  "mcpServers": {
    "my-server": {
      "url": "http://localhost:8000/mcp",
      "transport": "http"
    }
  }
}
```

## Project Structure

```
mcp-server-template/
├── server.py           # Single-file server — tools, transport, FastAPI app
├── requirements.txt    # Python dependencies
├── docker-compose.yml  # Local dev and production deployment
├── Dockerfile          # Multi-stage build
└── .gitignore
```

## Deployment

The Dockerfile uses a multi-stage build (builder + slim runtime). To deploy on AWS ECS:

```bash
docker build -t mcp-server .
docker tag mcp-server:latest <ecr-repo-uri>:latest
docker push <ecr-repo-uri>:latest
# Then deploy your ECS task definition pointing at the new image
```

## License

MIT
