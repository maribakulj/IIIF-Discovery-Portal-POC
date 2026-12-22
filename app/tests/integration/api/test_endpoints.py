"""REST endpoints wired to the real connectors, over recorded responses."""

import pytest
from app.main import create_app
from fastapi.testclient import TestClient
from recorded_web import (
    BODLEIAN_ID,
    GALLICA_ARK,
    GALLICA_MANIFEST,
    RecordedWeb,
)

client = TestClient(create_app())
pytestmark = pytest.mark.usefixtures("europeana_key")


def test_health() -> None:
    response = client.get("/api/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_sources() -> None:
    sources = {s["name"]: s for s in client.get("/api/sources").json()["sources"]}
    assert set(sources) == {"bodleian", "europeana", "gallica", "manifest_by_url"}
    assert all(source["healthy"] for source in sources.values())


def test_search_federates_the_three_institutions() -> None:
    response = client.post("/api/search", json={"query": "dante", "page": 1, "page_size": 6})
    assert response.status_code == 200
    body = response.json()
    counts = {
        name: sum(item["source"] == name for item in body["results"])
        for name in ("bodleian", "europeana", "gallica")
    }
    assert counts == {"bodleian": 6, "europeana": 6, "gallica": 6}
    assert body["total_estimated"] == 44 + 12648 + 567
    assert body["partial_failures"] == []


def test_failing_source_is_named_and_nothing_replaces_it(web: RecordedWeb) -> None:
    web.reply("https://openapi.bnf.fr/", "<html/>", status=403)
    body = client.post("/api/search", json={"query": "dante", "page_size": 6}).json()

    assert {item["source"] for item in body["results"]} == {"bodleian", "europeana"}
    assert [(f["source"], f["status"]) for f in body["partial_failures"]] == [("gallica", "error")]
    assert "gallica" not in body["sources_used"]


def test_every_source_down_gives_no_result_at_all(web: RecordedWeb) -> None:
    web.fail("https://")
    body = client.post("/api/search", json={"query": "dante"}).json()
    assert body["results"] == []
    assert {f["source"] for f in body["partial_failures"]} == {"bodleian", "europeana", "gallica"}


def test_every_search_result_can_be_read_back_by_id() -> None:
    items = [f"gallica:ark:/12148/{GALLICA_ARK}", f"bodleian:{BODLEIAN_ID}", "europeana:/446/LO10352360"]
    for item_id in items:
        response = client.get(f"/api/item/{item_id}")
        assert response.status_code == 200, item_id
        assert response.json()["id"] == item_id


def test_item_of_a_source_that_is_down_is_not_a_404(web: RecordedWeb) -> None:
    web.reply("https://digital.bodleian.ox.ac.uk/", status=503)
    response = client.get(f"/api/item/bodleian:{BODLEIAN_ID}")
    assert response.status_code == 502
    assert response.json()["error"] == "source_unavailable"


def test_unknown_item_and_mock_source_are_404() -> None:
    assert client.get("/api/item/gallica:ark:/12148/bpt6k1512248m").status_code == 404
    assert client.get("/api/item/mock:ms-1").status_code == 404


def test_resolve_manifest() -> None:
    payload = {"source": "gallica", "source_item_id": f"ark:/12148/{GALLICA_ARK}"}
    body = client.post("/api/resolve-manifest", json=payload).json()
    assert body["status"] == "resolved"
    assert body["manifest_url"] == GALLICA_MANIFEST


def test_import() -> None:
    url = f"https://gallica.bnf.fr/ark:/12148/{GALLICA_ARK}/f12.item"
    body = client.post("/api/import", json={"url": url}).json()
    assert body["detected_source"] == "gallica"
    assert body["manifest_status"] == "verified"


def test_import_rejects_unresolvable_host() -> None:
    response = client.post("/api/import", json={"url": "https://nowhere.invalid/items/1"})
    assert response.status_code == 400
    assert response.json()["error"] == "bad_request"


def test_item_rejects_invalid_global_id_format() -> None:
    response = client.get("/api/item/invalid-id")
    assert response.status_code == 400
    assert response.json()["error"] == "bad_request"


def test_import_rejects_non_http_url() -> None:
    response = client.post("/api/import", json={"url": "file:///etc/passwd"})
    assert response.status_code == 400
    assert response.json()["error"] == "bad_request"
