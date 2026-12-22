"""Async HTTP clients: one for the known sources, one for user-supplied URLs."""

from __future__ import annotations

import asyncio
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.request import getproxies

import httpx

from app.config.settings import settings
from app.utils.errors import UpstreamError
from app.utils.exchange_log import log_exchange
from app.utils.url_validation import is_forbidden_ip

_shared_client: httpx.AsyncClient | None = None
_untrusted_client: httpx.AsyncClient | None = None


class PinnedAddressTransport(httpx.AsyncBaseTransport):
    """Connect to the very address that was checked against SSRF rules.

    Validating a host name and then letting the HTTP library resolve it again
    leaves a window for DNS rebinding. Here the name is resolved once, every
    address is checked, and the connection goes to one of them. ``Host`` and the
    TLS server name (thus certificate verification) still use the original name.
    """

    def __init__(self, inner: httpx.AsyncBaseTransport | None = None) -> None:
        self._inner = inner or httpx.AsyncHTTPTransport()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        """Resolve, check, then send the request to the checked address."""

        host = request.url.host
        try:
            infos = await asyncio.get_running_loop().getaddrinfo(
                host, None, type=socket.SOCK_STREAM
            )
        except socket.gaierror as err:
            raise httpx.ConnectError(f"cannot resolve {host}", request=request) from err
        addresses = [str(info[4][0]) for info in infos]
        if not addresses or any(is_forbidden_ip(ip.split("%", 1)[0]) for ip in addresses):
            raise httpx.ConnectError(f"address of {host} is not allowed", request=request)

        pinned = httpx.Request(
            request.method,
            request.url.copy_with(host=addresses[0]),
            headers=request.headers,
            stream=request.stream,
            extensions={**request.extensions, "sni_hostname": host},
        )
        return await self._inner.handle_async_request(pinned)

    async def aclose(self) -> None:
        """Close the wrapped transport."""

        await self._inner.aclose()


def _get_or_create_client() -> httpx.AsyncClient:
    """Return the client used for the fixed hosts of the source connectors.

    It never follows redirects and must not be given user-supplied URLs: use
    :func:`build_untrusted_client` for those.
    """

    global _shared_client  # noqa: PLW0603
    if _shared_client is None or _shared_client.is_closed:
        timeout = httpx.Timeout(settings.request_timeout_seconds)
        _shared_client = httpx.AsyncClient(timeout=timeout, follow_redirects=False)
    return _shared_client


def _get_or_create_untrusted_client() -> httpx.AsyncClient:
    """Return the client used for user-supplied URLs.

    When the environment routes HTTP(S) through a proxy, the proxy resolves names
    and stays in charge: httpx gives its mounts priority over "all://". With
    ``ALL_PROXY`` alone, pinning would bypass the proxy, so it is left out.
    """

    global _untrusted_client  # noqa: PLW0603
    if _untrusted_client is None or _untrusted_client.is_closed:
        catch_all_proxy = "all" in getproxies()
        _untrusted_client = httpx.AsyncClient(
            timeout=httpx.Timeout(settings.request_timeout_seconds),
            follow_redirects=False,
            mounts=None if catch_all_proxy else {"all://": PinnedAddressTransport()},
        )
    return _untrusted_client


@asynccontextmanager
async def build_async_client() -> AsyncIterator[httpx.AsyncClient]:
    """Yield the shared client for known sources. The pool is kept alive."""

    yield _get_or_create_client()


async def fetch_json(url: str, *, params: dict[str, str | int] | None = None) -> dict[str, Any] | None:
    """Return the JSON object served by a known source, None for HTTP 404.

    Any other failure is raised as an :class:`UpstreamError` whose message names
    the host but never the full URL, which may hold an API key.
    """

    host = httpx.URL(url).host
    try:
        async with build_async_client() as client:
            response = await client.get(url, params=params, headers={"Accept": "application/json"})
    except httpx.TimeoutException as err:
        log_exchange(str(httpx.URL(url, params=params)), error="timeout")
        raise UpstreamError(f"{host} n'a pas répondu à temps") from err
    except httpx.HTTPError as err:
        log_exchange(str(httpx.URL(url, params=params)), error=type(err).__name__)
        raise UpstreamError(f"{host} est injoignable") from err
    log_exchange(str(response.url), status_code=response.status_code, body=response.content)
    if response.status_code == 404:
        return None
    if not response.is_success:
        raise UpstreamError(f"{host} a répondu HTTP {response.status_code}")
    try:
        data = response.json()
    except ValueError as err:
        raise UpstreamError(f"{host} n'a pas renvoyé de JSON") from err
    if not isinstance(data, dict):
        raise UpstreamError(f"{host} a renvoyé une réponse inattendue")
    return data


@asynccontextmanager
async def build_untrusted_client() -> AsyncIterator[httpx.AsyncClient]:
    """Yield the shared client for user-supplied URLs. The pool is kept alive."""

    yield _get_or_create_untrusted_client()


async def reset_shared_client() -> None:
    """Close both shared clients. Intended for application shutdown / tests."""

    global _shared_client, _untrusted_client  # noqa: PLW0603
    for client in (_shared_client, _untrusted_client):
        if client is not None and not client.is_closed:
            await client.aclose()
    _shared_client = None
    _untrusted_client = None
