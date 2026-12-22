"""BodleianConnector against recorded responses of Digital Bodleian."""

import asyncio

import pytest
from app.connectors.bodleian import BodleianConnector
from app.utils.errors import UpstreamError
from recorded_web import BODLEIAN_ID, BODLEIAN_MANIFEST, RecordedWeb

SEARCH = "https://digital.bodleian.ox.ac.uk/search/"


def _search(page: int, page_size: int, query: str = "dante"):
    return asyncio.run(BodleianConnector().search(query, {}, page, page_size))


def test_search_maps_the_recorded_members() -> None:
    response = _search(1, 10)

    assert response.total_estimated == 44
    item = response.results[0]
    assert item.id == f"bodleian:{BODLEIAN_ID}"
    assert item.title == "Divine Comedy."
    assert item.subtitle == "Bodleian Library MS. Canon. Ital. 108"
    # The service highlights the searched words with <em> tags.
    assert item.creators == ["Dante"]
    assert item.date_display == "14th century, second half"
    assert item.languages == ["it"]
    assert item.record_url == f"https://digital.bodleian.ox.ac.uk/objects/{BODLEIAN_ID}/"
    assert item.manifest_url == BODLEIAN_MANIFEST
    assert not any("<em>" in entry.title for entry in response.results)


def test_pages_of_any_size_cover_every_result_once() -> None:
    for page_size in (7, 20, 24, 100):
        ids: list[str] = []
        page = 1
        while True:
            response = _search(page, page_size)
            ids += [item.id for item in response.results]
            if not response.has_next_page:
                break
            page += 1
        assert len(ids) == 44, page_size
        assert len(set(ids)) == 44, page_size


def test_pages_that_do_not_exist_are_not_requested(web: RecordedWeb) -> None:
    response = _search(4, 24)

    assert response.results == []
    assert response.has_next_page is False
    assert [url.params.get("page") for url in web.asked("/search/")] == [None]


def test_search_without_result() -> None:
    response = _search(1, 24, query="zzzqqq")
    assert response.results == []
    assert response.total_estimated == 0


def test_failure_is_raised_and_not_replaced_by_other_data(web: RecordedWeb) -> None:
    web.reply(SEARCH, status=503)
    with pytest.raises(UpstreamError, match="HTTP 503"):
        _search(1, 24)
    web.fail(SEARCH)
    with pytest.raises(UpstreamError, match="injoignable"):
        _search(1, 24)


def test_get_item() -> None:
    connector = BodleianConnector()
    item = asyncio.run(connector.get_item(BODLEIAN_ID))
    assert item is not None
    assert item.title == "Divine Comedy."
    assert item.manifest_url == BODLEIAN_MANIFEST

    unknown = "00000000-0000-0000-0000-000000000000"
    assert asyncio.run(connector.get_item(unknown)) is None
    assert asyncio.run(connector.get_item("bodleian-ms-dante-1")) is None


@pytest.mark.parametrize(
    "url",
    [
        f"https://digital.bodleian.ox.ac.uk/objects/{BODLEIAN_ID}/",
        f"https://digital.bodleian.ox.ac.uk/objects/{BODLEIAN_ID}/surfaces/abc/",
        BODLEIAN_MANIFEST,
    ],
)
def test_bodleian_addresses_are_recognized(url: str) -> None:
    connector = BodleianConnector()
    assert asyncio.run(connector.resolve_manifest(record_url=url)) == BODLEIAN_MANIFEST
    item = asyncio.run(connector.find_by_record_url(url))
    assert item is not None
    assert item.source_item_id == BODLEIAN_ID


@pytest.mark.parametrize(
    "url",
    [
        "https://www.metmuseum.org/art/collection/objects/12345",
        f"https://example.org/objects/{BODLEIAN_ID}/",
        "https://digital.bodleian.ox.ac.uk/collections/dante/",
    ],
)
def test_other_addresses_are_ignored(url: str) -> None:
    assert asyncio.run(BodleianConnector().resolve_manifest(record_url=url)) is None


def test_healthcheck_reflects_the_service(web: RecordedWeb) -> None:
    assert asyncio.run(BodleianConnector().healthcheck()) == {"status": "ok"}
    web.fail(SEARCH)
    assert asyncio.run(BodleianConnector().healthcheck())["status"] == "error"
