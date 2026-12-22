"""Shared fixtures: every test runs offline, with fresh settings and caches."""

from __future__ import annotations

import socket
from collections.abc import Iterator

import httpx
import pytest
from app.api import dependencies
from app.config import settings as settings_module
from app.utils import http_client
from gallica import shared_rate_limiter
from recorded_web import RecordedWeb

_LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1", "testserver"}
_PUBLIC_ADDRESS = "93.184.215.14"


@pytest.fixture(autouse=True)
def _settings_snapshot() -> Iterator[None]:
    """Snapshot mutable settings fields; restore after the test.

    Many tests mutate ``settings`` directly. Without this guard a failure
    between ``set`` and a manual restore would leak into every later test.
    """

    snapshot = settings_module.settings.model_dump()
    try:
        yield
    finally:
        for key, value in snapshot.items():
            # Only reassign fields we already know about (pydantic-settings
            # validates on assignment; unknown fields would raise).
            setattr(settings_module.settings, key, value)


@pytest.fixture(autouse=True)
def _fresh_process_state(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Give each test its own registry, caches and HTTP clients."""

    cached = (
        dependencies.get_registry,
        dependencies.get_manifest_verifier,
        dependencies.get_source_service,
    )
    monkeypatch.setattr(http_client, "_shared_client", None)
    monkeypatch.setattr(http_client, "_untrusted_client", None)
    for provider in cached:
        provider.cache_clear()
    yield
    for provider in cached:
        provider.cache_clear()


@pytest.fixture(autouse=True)
def web(monkeypatch: pytest.MonkeyPatch) -> RecordedWeb:
    """Replace the network by recorded responses, except towards this machine."""

    fake = RecordedWeb()
    real_async = httpx.AsyncHTTPTransport.handle_async_request
    real_sync = httpx.HTTPTransport.handle_request
    real_getaddrinfo = socket.getaddrinfo

    async def handle_async(
        self: httpx.AsyncHTTPTransport, request: httpx.Request
    ) -> httpx.Response:
        if request.url.host in _LOCAL_HOSTS:
            return await real_async(self, request)
        return fake(request)

    def handle_sync(self: httpx.HTTPTransport, request: httpx.Request) -> httpx.Response:
        if request.url.host in _LOCAL_HOSTS:
            return real_sync(self, request)
        return fake(request)

    def getaddrinfo(host, port, *args, **kwargs):
        if host in _LOCAL_HOSTS or host is None:
            return real_getaddrinfo(host, port, *args, **kwargs)
        if str(host).endswith(".invalid"):
            raise socket.gaierror(socket.EAI_NONAME, "Name or service not known")
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (_PUBLIC_ADDRESS, port or 0))]

    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"):
        monkeypatch.delenv(name, raising=False)
        monkeypatch.delenv(name.lower(), raising=False)
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", handle_async)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", handle_sync)
    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    # Nothing leaves this machine: the BnF quotas need not be waited for.
    monkeypatch.setattr(shared_rate_limiter(), "intervals", {})
    return fake


@pytest.fixture()
def europeana_key() -> str:
    """Configure an Europeana key."""

    settings_module.settings.europeana_api_key = "api2demo"
    return "api2demo"
