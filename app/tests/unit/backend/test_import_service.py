"""ImportService: source detection and manifest check."""

import asyncio

import pytest
from app.api.dependencies import get_import_service
from app.models.import_models import ImportResponse
from app.utils.errors import BadRequestError
from recorded_web import (
    BODLEIAN_ID,
    EUROPEANA_ID_WITHOUT_MEDIA,
    GALLICA_ARK,
    GALLICA_MANIFEST,
    RecordedWeb,
)


def _import(url: str) -> ImportResponse:
    return asyncio.run(get_import_service().import_url(url))


def test_page_of_a_known_source_gives_the_item_and_a_checked_manifest() -> None:
    response = _import(f" https://gallica.bnf.fr/ark:/12148/{GALLICA_ARK}/f12.item ")

    assert response.detected_source == "gallica"
    assert response.item is not None
    assert response.item.id == f"gallica:ark:/12148/{GALLICA_ARK}"
    assert response.manifest_url == GALLICA_MANIFEST
    assert (response.manifest_status, response.canvas_count) == ("verified", 18)


def test_manifest_that_does_not_exist_is_not_returned() -> None:
    # The recorded web has the object but not its manifest.
    response = _import(f"https://digital.bodleian.ox.ac.uk/objects/{BODLEIAN_ID}/")
    assert response.item is not None
    assert response.manifest_status == "invalid"
    assert response.manifest_url is None


def test_object_unknown_to_its_source() -> None:
    response = _import("https://gallica.bnf.fr/ark:/12148/bpt6k1512248m")
    assert response.detected_source == "gallica"
    assert response.manifest_url is None
    assert "ne connaît pas" in (response.message or "")


def test_manifest_is_still_found_when_the_notice_is_unavailable(web: RecordedWeb) -> None:
    web.reply("https://openapi.bnf.fr/document/oaidc", status=403)
    response = _import(f"https://gallica.bnf.fr/ark:/12148/{GALLICA_ARK}")
    assert response.item is None
    assert response.manifest_status == "verified"
    assert "notice indisponible" in (response.message or "")


@pytest.mark.usefixtures("europeana_key")
def test_object_without_manifest() -> None:
    response = _import(f"https://www.europeana.eu/item{EUROPEANA_ID_WITHOUT_MEDIA}")
    assert response.item is not None
    assert response.manifest_url is None


@pytest.mark.parametrize(
    "url",
    [
        "https://example.com/",
        "https://www.metmuseum.org/art/collection/objects/12345",
        "https://archive.org/details/ark:/13960/t4wh3z57g",
    ],
)
def test_page_of_another_site_is_not_attributed_to_a_source(url: str) -> None:
    response = _import(url)
    assert response.detected_source is None
    assert response.manifest_url is None
    assert response.message


def test_forbidden_address_is_rejected() -> None:
    with pytest.raises(BadRequestError):
        _import("http://127.0.0.1/manifest.json")
