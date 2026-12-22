"""GallicaConnector against recorded responses of the BnF gateway."""

import asyncio

import httpx
import pytest
from app.config.settings import settings
from app.connectors.gallica import GallicaConnector
from app.utils.errors import UpstreamError
from recorded_web import GALLICA_ARK, GALLICA_MANIFEST, RecordedWeb, recorded

SRU = "https://openapi.bnf.fr/recherche/sru"
OAI = "https://openapi.bnf.fr/document/oaidc"


def _search(connector: GallicaConnector, query: str = "dante", page: int = 1, page_size: int = 6):
    return asyncio.run(connector.search(query, {}, page, page_size))


def test_search_maps_the_recorded_records() -> None:
    response = _search(GallicaConnector())

    assert len(response.results) == 6
    assert response.total_estimated == 567
    assert response.has_next_page is True
    item = response.results[1]
    assert item.id == "gallica:ark:/12148/btv1b10033406t"
    assert item.title == "Dante, Il Convito"
    assert item.creators == ["Dante Alighieri (1265-1321). Auteur du texte"]
    assert item.date_display == "1401-1500"
    assert item.languages == ["it"]
    assert item.object_type == "manuscript"
    assert item.institution == "Bibliothèque nationale de France"
    assert item.subtitle == "Département des Manuscrits. italien 1014"
    assert item.rights == "domaine public"
    assert item.record_url == "https://gallica.bnf.fr/ark:/12148/btv1b10033406t"
    assert item.manifest_url == (
        "https://openapi.bnf.fr/iiif/presentation/v3/ark:/12148/btv1b10033406t/manifest.json"
    )


def test_search_asks_for_the_requested_window_with_a_quoted_query(web: RecordedWeb) -> None:
    # The recorded answer is a first page: the SDK refuses it as the third one.
    with pytest.raises(UpstreamError, match="nextRecordPosition"):
        _search(GallicaConnector(), query='say "hi" or dc.type any x', page=3, page_size=10)

    sent = web.asked("/sru")[0].params
    assert sent["startRecord"] == "21"
    assert sent["maximumRecords"] == "10"
    quoted = '"say \\"hi\\" or dc.type any x"'
    assert sent["query"] == f"dc.title all {quoted} or dc.creator all {quoted} or dc.subject all {quoted}"


def test_search_with_fewer_results_than_the_page_size(web: RecordedWeb) -> None:
    """The service announces record 25 as the next one, out of 4."""

    web.reply(SRU, recorded("gallica_search_last_page.xml"))
    response = _search(GallicaConnector(), page_size=24)
    assert len(response.results) == response.total_estimated == 4
    assert response.has_next_page is False
    assert response.partial_failures == []


def test_page_missing_records_is_reported(web: RecordedWeb) -> None:
    body = recorded("gallica_search_last_page.xml").replace(
        b"<srw:numberOfRecords>4<", b"<srw:numberOfRecords>9<"
    )
    web.reply(SRU, body)
    response = _search(GallicaConnector(), page_size=24)
    assert len(response.results) == 4
    assert [failure.status for failure in response.partial_failures] == ["degraded"]


def test_same_search_is_served_from_the_cache(web: RecordedWeb) -> None:
    connector = GallicaConnector()

    async def twice() -> None:
        await connector.search("dante", {}, 1, 6)
        await connector.search("dante", {}, 1, 6)

    asyncio.run(twice())
    assert len(web.asked("/sru")) == 1


def test_page_larger_than_the_service_allows_is_reported(web: RecordedWeb) -> None:
    response = _search(GallicaConnector(), page_size=100)

    assert web.asked("/sru")[0].params["maximumRecords"] == "50"
    assert response.partial_failures[0].status == "degraded"


def test_partner_document_keeps_its_own_address_and_has_no_manifest(web: RecordedWeb) -> None:
    web.reply(SRU, recorded("gallica_search_partner.xml"))
    item = _search(GallicaConnector()).results[0]

    assert item.source_item_id == "https://www.e-rara.ch/doi/10.3931/e-rara-21817"
    assert item.record_url == item.source_item_id
    assert item.manifest_url is None
    assert item.normalization_warnings == ["external_document"]


@pytest.mark.parametrize("status", [403, 500, 503])
def test_failure_is_raised_and_not_replaced_by_other_data(web: RecordedWeb, status: int) -> None:
    web.reply(SRU, "<html/>", status=status)
    with pytest.raises(UpstreamError, match="Gallica"):
        _search(GallicaConnector())


def test_search_is_not_retried_within_the_federated_timeout(web: RecordedWeb) -> None:
    web.fail(SRU, httpx.ConnectError)
    with pytest.raises(UpstreamError):
        _search(GallicaConnector())
    assert len(web.asked("/sru")) == 1


def test_searches_beyond_the_quota_are_refused_at_once(web: RecordedWeb) -> None:
    connector = GallicaConnector()
    connector._search_interval = settings.request_timeout_seconds

    async def burst() -> None:
        await connector.search("one", {}, 1, 6)
        with pytest.raises(UpstreamError, match="quota"):
            await connector.search("two", {}, 1, 6)

    asyncio.run(burst())
    assert len(web.asked("/sru")) == 1


def test_get_item_reads_the_notice() -> None:
    item = asyncio.run(GallicaConnector().get_item(f"ark:/12148/{GALLICA_ARK}"))

    assert item is not None
    assert item.title == "Abraham Cresques ? Atlas de cartes marines, dit [Atlas catalan]."
    assert item.date_display == "1370-1380"
    assert item.object_type == "manuscript"
    assert item.manifest_url == GALLICA_MANIFEST


@pytest.mark.parametrize("item_id", ["ark:/12148/bpt6k1512248m", "gallica-record-0"])
def test_get_item_returns_none_when_unknown(item_id: str) -> None:
    assert asyncio.run(GallicaConnector().get_item(item_id)) is None


def test_get_item_does_not_take_an_outage_for_an_absence(web: RecordedWeb) -> None:
    web.reply(OAI, status=403)
    with pytest.raises(UpstreamError):
        asyncio.run(GallicaConnector().get_item(f"ark:/12148/{GALLICA_ARK}"))


@pytest.mark.parametrize(
    "url",
    [
        f"https://gallica.bnf.fr/ark:/12148/{GALLICA_ARK}",
        f"https://gallica.bnf.fr/ark:/12148/{GALLICA_ARK}/f12.item",
        f"https://gallica.bnf.fr/ark:/12148/{GALLICA_ARK}.item?lang=fr",
        f"https://gallica.bnf.fr/iiif/ark:/12148/{GALLICA_ARK}/manifest.json",
        GALLICA_MANIFEST,
    ],
)
def test_every_gallica_address_leads_to_one_manifest(url: str) -> None:
    assert asyncio.run(GallicaConnector().resolve_manifest(record_url=url)) == GALLICA_MANIFEST


@pytest.mark.parametrize(
    "url",
    [
        "https://archive.org/details/ark:/13960/t4wh3z57g",
        f"https://example.org/ark:/12148/{GALLICA_ARK}",
        "https://gallica.bnf.fr/accueil/fr",
    ],
)
def test_other_addresses_are_ignored(url: str) -> None:
    connector = GallicaConnector()
    assert asyncio.run(connector.resolve_manifest(record_url=url)) is None
    assert asyncio.run(connector.find_by_record_url(url)) is None


def test_healthcheck_does_not_use_the_search_quota(web: RecordedWeb) -> None:
    assert asyncio.run(GallicaConnector().healthcheck()) == {"status": "ok"}
    assert web.asked("/sru") == []

    web.reply(OAI, status=403)
    report = asyncio.run(GallicaConnector().healthcheck())
    assert report["status"] == "error"
