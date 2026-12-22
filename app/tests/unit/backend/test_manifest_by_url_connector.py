"""ManifestByUrlConnector only returns what a server confirmed."""

import asyncio

import pytest
from app.connectors.manifest_by_url_connector import ManifestByUrlConnector
from app.utils.manifest_verifier import ManifestVerifier
from recorded_web import RecordedWeb, recorded

NOTICE = "https://example.org/item/123"


def _resolve(url: str) -> str | None:
    connector = ManifestByUrlConnector(ManifestVerifier())
    return asyncio.run(connector.resolve_manifest(record_url=url))


@pytest.mark.parametrize("path", ["/iiif/123/manifest", "/objects/123.json"])
def test_direct_manifest_whatever_its_address(web: RecordedWeb, path: str) -> None:
    url = f"https://example.org{path}"
    web.reply(url, recorded("gallica_manifest_v3.json"))
    assert _resolve(url) == url


def test_manifest_next_to_a_notice(web: RecordedWeb) -> None:
    web.reply(f"{NOTICE}/iiif/manifest", recorded("europeana_manifest_v2.json"))
    web.reply(NOTICE, "<html/>")
    # The longer prefix is registered first, hence answers first.
    assert _resolve(f"{NOTICE}?lang=fr") == f"{NOTICE}/iiif/manifest"


def test_page_without_manifest_gives_nothing(web: RecordedWeb) -> None:
    web.reply("https://example.org/", "<html/>")
    assert _resolve("https://example.org/") is None
    assert _resolve(NOTICE) is None


def test_manifest_named_by_a_viewer_link(web: RecordedWeb) -> None:
    target = "https://example.org/m.json"
    web.reply(target, recorded("gallica_manifest_v3.json"))
    assert _resolve(f"https://viewer.example.org/?manifest={target}") == target


def test_unreachable_manifest_is_kept_but_not_guessed(web: RecordedWeb) -> None:
    web.reply("https://example.org/", status=403)
    assert _resolve("https://example.org/123/manifest.json") == "https://example.org/123/manifest.json"
    assert _resolve(NOTICE) is None
