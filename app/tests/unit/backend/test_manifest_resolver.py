"""Tests for ManifestResolver service."""

import asyncio

import pytest
from app.api.dependencies import get_manifest_resolver
from app.models.manifest_models import ResolveManifestRequest, ResolveManifestResponse
from app.utils.errors import NotFoundError, UpstreamError
from recorded_web import BODLEIAN_ID, GALLICA_ARK, GALLICA_MANIFEST, RecordedWeb


def _resolve(source: str, item_id: str) -> ResolveManifestResponse:
    request = ResolveManifestRequest(source=source, source_item_id=item_id)
    return asyncio.run(get_manifest_resolver().resolve(request))


def test_resolved_means_the_manifest_was_read() -> None:
    result = _resolve("gallica", f"ark:/12148/{GALLICA_ARK}")
    assert result.status == "resolved"
    assert result.manifest_url == GALLICA_MANIFEST
    assert result.canvas_count == 18


def test_announced_manifest_that_does_not_exist_is_not_found() -> None:
    result = _resolve("bodleian", BODLEIAN_ID)
    assert result.status == "not_found"
    assert result.manifest_url is None


def test_manifest_that_cannot_be_checked_is_unverified(web: RecordedWeb) -> None:
    web.reply(GALLICA_MANIFEST, status=429)
    result = _resolve("gallica", f"ark:/12148/{GALLICA_ARK}")
    assert result.status == "unverified"
    assert result.manifest_url == GALLICA_MANIFEST


def test_unknown_item_is_not_found() -> None:
    assert _resolve("gallica", "ark:/12148/bpt6k1512248m").status == "not_found"


def test_source_outage_is_raised(web: RecordedWeb) -> None:
    web.reply("https://digital.bodleian.ox.ac.uk/", status=503)
    with pytest.raises(UpstreamError):
        _resolve("bodleian", BODLEIAN_ID)


def test_unknown_source_is_raised() -> None:
    with pytest.raises(NotFoundError, match="Unknown source"):
        _resolve("unknown", "x")
