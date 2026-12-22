"""ManifestVerifier: what counts as a manifest that a viewer can display."""

import asyncio
import json
import socket

import httpx
import pytest
from app.config.settings import settings
from app.utils.http_client import PinnedAddressTransport
from app.utils.manifest_verifier import ManifestVerifier
from recorded_web import EUROPEANA_MANIFEST, GALLICA_MANIFEST, RecordedWeb, recorded

URL = "https://example.org/manifest.json"


def _verify(url: str = URL):
    return asyncio.run(ManifestVerifier().verify(url))


@pytest.mark.parametrize(
    ("url", "canvas_count", "label"),
    [
        (GALLICA_MANIFEST, 18, "BnF. Département des Manuscrits. Espagnol 30"),
        (EUROPEANA_MANIFEST, 1, "Dante"),
    ],
)
def test_recorded_v3_and_v2_manifests_are_verified(url: str, canvas_count: int, label: str) -> None:
    check = _verify(url)
    assert (check.status, check.canvas_count, check.label) == ("verified", canvas_count, label)


@pytest.mark.parametrize(
    "content",
    [
        b"<html>manifest</html>",
        b"[]",
        b'{"type": "Collection", "items": []}',
        b'{"type": "Manifest", "items": []}',
        b"[" * 100_000,
        recorded("europeana_manifest_without_canvas.json"),
        recorded("bodleian_object.json"),
    ],
)
def test_other_answers_are_invalid(web: RecordedWeb, content: bytes) -> None:
    web.reply(URL, content)
    assert _verify().status == "invalid"


def test_missing_manifest_is_invalid() -> None:
    assert _verify().status == "invalid"


@pytest.mark.parametrize("status", [401, 403, 429, 500, 503])
def test_refusal_is_not_an_absence(web: RecordedWeb, status: int) -> None:
    web.reply(URL, status=status)
    check = _verify()
    assert check.status == "unverified"
    assert str(status) in (check.message or "")


def test_unreachable_server_is_asked_again_next_time(web: RecordedWeb) -> None:
    verifier = ManifestVerifier()

    async def run() -> None:
        web.fail(URL, httpx.ReadTimeout)
        assert (await verifier.verify(URL)).status == "unverified"
        web.reply(URL, recorded("gallica_manifest_v3.json"))
        assert (await verifier.verify(URL)).status == "verified"
        assert (await verifier.verify(URL)).status == "verified"

    asyncio.run(run())
    assert len(web.requests) == 2


def test_quota_is_respected_without_waiting(web: RecordedWeb) -> None:
    verifier = ManifestVerifier()

    async def run() -> None:
        first = await verifier.verify(GALLICA_MANIFEST, min_interval_seconds=60)
        other = GALLICA_MANIFEST.replace("btv1b55002481n", "btv1b10033406t")
        second = await verifier.verify(other, min_interval_seconds=60)
        assert (first.status, second.status) == ("verified", "unverified")
        assert "quota" in (second.message or "")

    asyncio.run(run())
    assert len(web.requests) == 1


def test_oversized_manifest_is_not_read_to_the_end(web: RecordedWeb) -> None:
    settings.manifest_check_max_bytes = 1000
    web.reply(URL, json.dumps({"type": "Manifest", "label": "x" * 5000}))
    assert _verify().status == "unverified"


def test_redirect_is_followed(web: RecordedWeb) -> None:
    web.reply("https://example.org/old", status=302, headers={"location": GALLICA_MANIFEST})
    check = _verify("https://example.org/old")
    assert check.status == "verified"
    assert check.manifest_url == "https://example.org/old"


@pytest.mark.parametrize("target", ["http://127.0.0.1/x", "http://169.254.169.254/x", "file:///etc/passwd"])
def test_redirect_to_a_forbidden_address_is_not_followed(web: RecordedWeb, target: str) -> None:
    web.reply("https://example.org/old", status=302, headers={"location": target})
    assert _verify("https://example.org/old").status == "invalid"
    assert len(web.requests) == 1


def test_redirect_loop_ends(web: RecordedWeb) -> None:
    web.reply(URL, status=302, headers={"location": URL})
    assert _verify().status == "invalid"


class _Spy(httpx.AsyncBaseTransport):
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(200)


def _get_through(spy: _Spy) -> httpx.Response:
    async def run() -> httpx.Response:
        async with httpx.AsyncClient(transport=PinnedAddressTransport(spy)) as client:
            return await client.get("https://example.org/x")

    return asyncio.run(run())


def test_connection_goes_to_the_checked_address() -> None:
    spy = _Spy()
    assert _get_through(spy).status_code == 200
    sent = spy.requests[0]
    assert sent.url.host == "93.184.215.14"
    assert sent.headers["host"] == "example.org"
    assert sent.extensions["sni_hostname"] == "example.org"


def test_name_rebound_to_a_private_address_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    """The name passed validation earlier, then changed address before the request."""

    monkeypatch.setattr(
        socket,
        "getaddrinfo",
        lambda *_, **__: [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.0.0.1", 0))],
    )
    spy = _Spy()
    with pytest.raises(httpx.ConnectError, match="not allowed"):
        _get_through(spy)
    assert spy.requests == []
