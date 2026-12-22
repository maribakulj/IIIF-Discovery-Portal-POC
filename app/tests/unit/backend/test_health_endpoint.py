"""Tests for the enriched health endpoint."""

import pytest
from app.main import create_app
from fastapi.testclient import TestClient
from recorded_web import RecordedWeb

client = TestClient(create_app())


@pytest.mark.usefixtures("europeana_key")
def test_health_names_every_connector() -> None:
    body = client.get("/api/health").json()
    assert body["status"] == "ok"
    assert body["duration_ms"] >= 0
    assert set(body["connectors"]) == {"bodleian", "europeana", "gallica", "manifest_by_url"}


@pytest.mark.usefixtures("europeana_key")
def test_health_reports_an_outage_then_the_recovery(web: RecordedWeb) -> None:
    web.reply("https://digital.bodleian.ox.ac.uk/", status=503)
    body = client.get("/api/health").json()
    assert body["status"] == "degraded"
    assert body["connectors"]["bodleian"] == "error"
    assert body["connectors"]["gallica"] == "ok"

    web._overrides.clear()
    assert client.get("/api/health").json()["connectors"]["bodleian"] == "ok"


@pytest.mark.usefixtures("europeana_key")
def test_health_and_sources_share_one_check(web: RecordedWeb) -> None:
    client.get("/api/health")
    client.get("/api/sources")
    client.get("/api/health")
    assert len(web.asked("digital.bodleian.ox.ac.uk")) == 1
