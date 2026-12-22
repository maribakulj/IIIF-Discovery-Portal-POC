"""End-to-end test of the streamable-http MCP transport.

Launches ``clafoutis-mcp-http`` in a subprocess on a random port, waits
for it to accept connections, connects with the official MCP streamable
HTTP client, and exercises the same surface as the stdio roundtrip test.

Skipped when the ``mcp`` extra is not installed.
"""

from __future__ import annotations

import asyncio
import os
import socket
import subprocess
import sys
import time

import httpx
import pytest

pytest.importorskip("mcp")
from mcp import ClientSession  # noqa: E402
from mcp.client.streamable_http import streamablehttp_client  # noqa: E402


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def _wait_for(host: str, port: int, timeout: float = 5.0) -> None:
    deadline = time.monotonic() + timeout
    last_err: Exception | None = None
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.5):
                return
        except OSError as err:
            last_err = err
            time.sleep(0.1)
    raise RuntimeError(f"MCP HTTP server did not start on {host}:{port}: {last_err!r}")


@pytest.fixture()
def http_server() -> subprocess.Popen:
    port = _free_port()
    env = os.environ.copy()
    env["CLAFOUTIS_MCP_HOST"] = "127.0.0.1"
    env["CLAFOUTIS_MCP_PORT"] = str(port)
    env["CLAFOUTIS_MCP_ALLOWED_HOSTS"] = "mcp.example.org"
    # The server runs in its own process: the fictional source replaces the remote
    # ones, whose addresses lead nowhere.
    env["CLAFOUTIS_ENABLE_MOCK_SOURCE"] = "true"
    env["CLAFOUTIS_GALLICA_API_BASE_URL"] = "http://127.0.0.1:9"
    env["CLAFOUTIS_BODLEIAN_API_BASE_URL"] = "http://127.0.0.1:9"
    env["CLAFOUTIS_EUROPEANA_API_KEY"] = ""
    env["NO_PROXY"] = "127.0.0.1"
    process = subprocess.Popen(
        [sys.executable, "-c", "from app.mcp.server import run_http; run_http()"],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    try:
        _wait_for("127.0.0.1", port)
        process.port = port  # type: ignore[attr-defined]
        yield process
    finally:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()


def test_streamable_http_transport_roundtrip(http_server: subprocess.Popen) -> None:
    port = http_server.port  # type: ignore[attr-defined]

    async def check() -> None:
        endpoint = f"http://127.0.0.1:{port}/mcp"
        async with (
            streamablehttp_client(endpoint) as (read, write, _meta),
            ClientSession(read, write) as session,
        ):
            await session.initialize()

            tools = await session.list_tools()
            assert {t.name for t in tools.tools} >= {
                "search_items",
                "list_sources",
                "open_in_mirador",
            }

            sources = await session.list_resources()
            assert any(
                str(r.uri) == "clafoutis://sources" for r in sources.resources
            )

            result = await session.call_tool(
                "search_items", {"query": "book", "page_size": 3, "sources": ["mock"]}
            )
            assert result.structuredContent is not None
            assert "results" in result.structuredContent

    asyncio.run(check())


@pytest.mark.parametrize(
    ("host", "accepted"),
    [
        ("127.0.0.1", True),
        ("mcp.example.org", True),
        ("mcp.example.org:443", True),
        ("other.example.org", False),
    ],
)
def test_only_named_hosts_are_answered(
    http_server: subprocess.Popen, host: str, accepted: bool
) -> None:
    """A public deployment answers under its own name, and under no other."""

    initialize = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "test", "version": "0"},
        },
    }
    response = httpx.post(
        f"http://127.0.0.1:{http_server.port}/mcp",  # type: ignore[attr-defined]
        json=initialize,
        headers={"Host": host, "Accept": "application/json, text/event-stream"},
        timeout=10,
    )
    assert response.status_code == (200 if accepted else 421)
