"""EuropeanaConnector against recorded responses of the Search API."""

import asyncio
import json

import pytest
from app.config.settings import settings
from app.connectors.europeana import EuropeanaConnector
from app.utils.errors import UpstreamError
from app.utils.holder_manifests import holder_manifest_url
from recorded_web import (
    EUROPEANA_ID,
    EUROPEANA_ID_WITHOUT_MEDIA,
    EUROPEANA_MANIFEST,
    GALLICA_MANIFEST,
    RecordedWeb,
    recorded,
)

API = "https://api.europeana.eu/"


def _search(page: int = 1, page_size: int = 6):
    return asyncio.run(EuropeanaConnector().search("dante", {}, page, page_size))


@pytest.mark.usefixtures("europeana_key")
def test_search_maps_the_recorded_records() -> None:
    response = _search()

    assert response.total_estimated == 12648
    assert response.has_next_page is True
    item = response.results[0]
    assert item.id == f"europeana:{EUROPEANA_ID}"
    assert item.title == "Dante"
    assert item.creators == ["Zingarelli, Nicola"]
    assert item.date_display == "1901/2000"
    assert item.languages == ["it"]
    assert item.institution == "Provincial Library Magna Capitana"
    assert item.license == "http://rightsstatements.org/vocab/NoC-OKLR/1.0/"
    assert item.manifest_url == EUROPEANA_MANIFEST
    assert any(entry.object_type == "image" for entry in response.results)


@pytest.mark.usefixtures("europeana_key")
def test_authority_uri_is_not_shown_as_a_creator(web: RecordedWeb) -> None:
    web.reply(API, recorded("europeana_search_creator_uris.json"))
    unnamed, named = _search(page_size=4).results[:2]

    assert unnamed.creators == []
    assert unnamed.normalization_warnings == ["creator_without_name"]
    assert named.creators == ["Dante <Alighieri>"]
    assert named.normalization_warnings == []


@pytest.mark.usefixtures("europeana_key")
def test_manifest_of_the_holding_library_is_preferred(web: RecordedWeb) -> None:
    """Europeana gives one image of this volume, its library all 454."""

    payload = json.loads(recorded("europeana_search_creator_uris.json"))
    first, *_ = payload["items"]
    assert first["edmIsShownAt"] == ["http://mdz-nbn-resolving.de/urn:nbn:de:bvb:12-bsb11319984-3"]
    web.reply(API, json.dumps(payload))
    item = _search(page_size=4).results[0]
    assert item.manifest_url == (
        "https://api.digitale-sammlungen.de/iiif/presentation/v2/bsb11319984/manifest"
    )
    assert item.has_iiif_manifest is True

    first["type"] = "SOUND"
    web.reply(API, json.dumps(payload))
    item = _search(page_size=4).results[0]
    assert item.manifest_url == f"https://iiif.europeana.eu/presentation{first['id']}/manifest"


@pytest.mark.parametrize(
    ("page", "manifest"),
    [
        ("https://gallica.bnf.fr/ark:/12148/btv1b55002481n", GALLICA_MANIFEST),
        ("https://gallica.bnf.fr/ark:/12148/btv1b55002481n/f12", None),
        ("https://gallica.bnf.fr.example.org/ark:/12148/btv1b55002481n", None),
        (
            "http://mdz-nbn-resolving.de/urn:nbn:de:bvb:12-bsb00066631-6%20"
            "http://mdz-nbn-resolving.de/urn:nbn:de:bvb:12-bsb10686615-0",
            None,
        ),
        (None, None),
    ],
)
def test_only_the_address_of_one_whole_object_gives_a_manifest(
    page: str | None, manifest: str | None
) -> None:
    assert holder_manifest_url(page) == manifest


def test_api_key_never_leaves_the_connector(europeana_key: str) -> None:
    """The ``guid`` served by Europeana carries the key of the caller."""

    assert europeana_key not in _search().model_dump_json()


@pytest.mark.usefixtures("europeana_key")
def test_record_without_digital_object_has_no_manifest() -> None:
    connector = EuropeanaConnector()
    item = asyncio.run(connector.get_item(EUROPEANA_ID_WITHOUT_MEDIA))
    assert item is not None
    assert item.manifest_url is None
    assert item.has_iiif_manifest is False
    assert asyncio.run(connector.resolve_manifest(item=item, record_url=item.record_url)) is None


@pytest.mark.usefixtures("europeana_key")
def test_pagination_stops_where_the_api_does(web: RecordedWeb) -> None:
    last = _search(page=42, page_size=24)
    assert last.has_next_page is False
    assert web.asked("search.json")[-1].params["rows"] == "16"

    beyond = _search(page=43, page_size=24)
    assert web.asked("search.json")[-1].params["rows"] == "0"
    assert beyond.has_next_page is False


def test_missing_key_is_reported(web: RecordedWeb) -> None:
    settings.europeana_api_key = ""
    with pytest.raises(UpstreamError, match="CLAFOUTIS_EUROPEANA_API_KEY"):
        _search()
    report = asyncio.run(EuropeanaConnector().healthcheck())
    assert report == {"status": "error", "reason": "missing_api_key"}
    assert web.requests == []


def test_failure_does_not_reveal_the_key(web: RecordedWeb, europeana_key: str) -> None:
    web.reply(API, status=500)
    with pytest.raises(UpstreamError) as caught:
        _search()
    assert europeana_key not in str(caught.value)


@pytest.mark.usefixtures("europeana_key")
def test_get_item_unknown() -> None:
    connector = EuropeanaConnector()
    assert asyncio.run(connector.get_item("/0/unknown")) is None
    assert asyncio.run(connector.get_item('x" OR "y')) is None


@pytest.mark.parametrize(
    ("url", "manifest"),
    [
        (f"https://www.europeana.eu/item{EUROPEANA_ID}", EUROPEANA_MANIFEST),
        (f"https://www.europeana.eu/fr/item{EUROPEANA_ID}?q=dante", EUROPEANA_MANIFEST),
        (EUROPEANA_MANIFEST, EUROPEANA_MANIFEST),
        (f"https://example.org/item{EUROPEANA_ID}", None),
        ("https://www.europeana.eu/fr/collections", None),
    ],
)
def test_only_europeana_addresses_are_recognized(url: str, manifest: str | None) -> None:
    assert asyncio.run(EuropeanaConnector().resolve_manifest(record_url=url)) == manifest
