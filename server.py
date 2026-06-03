"""
MCP server built with FastAPI.

Implements the Model Context Protocol over HTTP/SSE, exposing tools that
LLM clients (Claude Desktop, Cursor, custom agents) can call at runtime.
"""

from __future__ import annotations

import asyncio
import json
import logging
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Annotated, Any

import httpx
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Schema models
# ---------------------------------------------------------------------------


class ToolInputSchema(BaseModel):
    type: str = "object"
    properties: dict[str, Any]
    required: list[str] = Field(default_factory=list)


class Tool(BaseModel):
    name: str
    description: str
    inputSchema: ToolInputSchema


class CallToolRequest(BaseModel):
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class MCPRequest(BaseModel):
    jsonrpc: str = "2.0"
    id: str | int | None = None
    method: str
    params: dict[str, Any] = Field(default_factory=dict)


class MCPResponse(BaseModel):
    jsonrpc: str = "2.0"
    id: str | int | None = None
    result: Any = None
    error: dict[str, Any] | None = None


# ---------------------------------------------------------------------------
# Tool registry
# ---------------------------------------------------------------------------

TOOLS: list[Tool] = [
    Tool(
        name="echo",
        description="Echo a message back. Useful for testing connectivity.",
        inputSchema=ToolInputSchema(
            properties={"message": {"type": "string", "description": "Text to echo"}},
            required=["message"],
        ),
    ),
    Tool(
        name="fetch_url",
        description="Fetch the text content of a URL (GET request, plain text response).",
        inputSchema=ToolInputSchema(
            properties={
                "url": {"type": "string", "description": "URL to fetch"},
                "timeout": {
                    "type": "number",
                    "description": "Request timeout in seconds (default 10)",
                },
            },
            required=["url"],
        ),
    ),
    Tool(
        name="system_info",
        description="Return basic server runtime information (Python version, uptime).",
        inputSchema=ToolInputSchema(properties={}),
    ),
]

_start_time = time.time()


async def call_tool(name: str, arguments: dict[str, Any]) -> dict[str, Any]:
    """Dispatch a tool call and return a MCP-compatible content block."""
    if name == "echo":
        message = arguments.get("message", "")
        return {"type": "text", "text": message}

    if name == "fetch_url":
        url: str = arguments["url"]
        timeout: float = float(arguments.get("timeout", 10))
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.get(url)
            response.raise_for_status()
        return {"type": "text", "text": response.text[:4096]}

    if name == "system_info":
        import platform
        import sys

        uptime = round(time.time() - _start_time, 1)
        info = {
            "python": sys.version,
            "platform": platform.platform(),
            "uptime_seconds": uptime,
        }
        return {"type": "text", "text": json.dumps(info, indent=2)}

    raise ValueError(f"Unknown tool: {name}")


# ---------------------------------------------------------------------------
# MCP request handler
# ---------------------------------------------------------------------------


async def handle_mcp(request: MCPRequest) -> MCPResponse:
    method = request.method

    if method == "initialize":
        return MCPResponse(
            id=request.id,
            result={
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "mcp-server-template", "version": "1.0.0"},
            },
        )

    if method == "tools/list":
        return MCPResponse(
            id=request.id,
            result={"tools": [t.model_dump() for t in TOOLS]},
        )

    if method == "tools/call":
        tool_name: str = request.params.get("name", "")
        arguments: dict[str, Any] = request.params.get("arguments", {})
        try:
            content = await call_tool(tool_name, arguments)
            return MCPResponse(id=request.id, result={"content": [content]})
        except ValueError as exc:
            return MCPResponse(
                id=request.id,
                error={"code": -32601, "message": str(exc)},
            )
        except Exception as exc:
            log.exception("Tool %s raised an error", tool_name)
            return MCPResponse(
                id=request.id,
                error={"code": -32603, "message": str(exc)},
            )

    if method == "ping":
        return MCPResponse(id=request.id, result={})

    return MCPResponse(
        id=request.id,
        error={"code": -32601, "message": f"Method not found: {method}"},
    )


# ---------------------------------------------------------------------------
# SSE session management
# ---------------------------------------------------------------------------

_sse_queues: dict[str, asyncio.Queue[str]] = {}


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    log.info("MCP server starting")
    yield
    log.info("MCP server shutting down")


# ---------------------------------------------------------------------------
# FastAPI application
# ---------------------------------------------------------------------------

app = FastAPI(
    title="MCP Server Template",
    description="Production-ready Model Context Protocol server built with FastAPI.",
    version="1.0.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok", "server": "mcp-server-template"}


@app.post("/mcp")
async def mcp_endpoint(request: MCPRequest) -> MCPResponse:
    """Standard HTTP transport for MCP (request/response)."""
    return await handle_mcp(request)


@app.get("/sse")
async def sse_connect(
    accept: Annotated[str, Header()] = "text/event-stream",
) -> StreamingResponse:
    """SSE transport: client connects here to receive events."""
    session_id = str(uuid.uuid4())
    queue: asyncio.Queue[str] = asyncio.Queue()
    _sse_queues[session_id] = queue

    async def event_stream() -> AsyncIterator[str]:
        # Send the session endpoint as the first event
        yield f"event: endpoint\ndata: /sse/{session_id}/message\n\n"
        try:
            while True:
                data = await asyncio.wait_for(queue.get(), timeout=30)
                yield f"data: {data}\n\n"
        except asyncio.TimeoutError:
            yield "event: ping\ndata: {}\n\n"
        except asyncio.CancelledError:
            pass
        finally:
            _sse_queues.pop(session_id, None)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@app.post("/sse/{session_id}/message")
async def sse_message(session_id: str, request: MCPRequest) -> JSONResponse:
    """SSE transport: client posts messages here; responses go back over SSE."""
    queue = _sse_queues.get(session_id)
    if queue is None:
        raise HTTPException(status_code=404, detail="Session not found")

    response = await handle_mcp(request)
    await queue.put(response.model_dump_json())
    return JSONResponse({"status": "accepted"}, status_code=202)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("server:app", host="0.0.0.0", port=8000, reload=True)
