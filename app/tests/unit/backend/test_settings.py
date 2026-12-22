"""Settings environment aliases tests."""

import pytest
from app.config.settings import Settings, obsolete_environment_warnings
from pydantic import ValidationError


def test_europeana_api_key_reads_clafoutis_prefixed_env(monkeypatch) -> None:
    """Europeana API key should be loaded from CLAFOUTIS_EUROPEANA_API_KEY first."""

    monkeypatch.setenv("CLAFOUTIS_EUROPEANA_API_KEY", "prefixed-key")
    monkeypatch.delenv("EUROPEANA_API_KEY", raising=False)
    monkeypatch.delenv("HF_TOKEN", raising=False)

    loaded = Settings()

    assert loaded.europeana_api_key == "prefixed-key"


def test_hugging_face_token_is_never_used_as_an_api_key(monkeypatch) -> None:
    """It would be sent to Europeana in the address of every request."""

    monkeypatch.delenv("CLAFOUTIS_EUROPEANA_API_KEY", raising=False)
    monkeypatch.delenv("EUROPEANA_API_KEY", raising=False)
    monkeypatch.setenv("HF_TOKEN", "hf-secret-token")

    assert Settings().europeana_api_key == ""
    warnings = obsolete_environment_warnings({"HF_TOKEN": "hf-secret-token"})
    assert len(warnings) == 1
    assert "hf-secret-token" not in warnings[0]


def test_variables_of_the_previous_version_are_reported() -> None:
    warnings = obsolete_environment_warnings({"CLAFOUTIS_GALLICA_USE_FIXTURES": "true"})
    assert warnings == ["CLAFOUTIS_GALLICA_USE_FIXTURES is ignored: fixture data has been removed"]
    assert obsolete_environment_warnings({"CLAFOUTIS_EUROPEANA_API_KEY": "k", "HF_TOKEN": "t"}) == []


def test_mock_source_is_disabled_by_default(monkeypatch) -> None:
    monkeypatch.delenv("CLAFOUTIS_ENABLE_MOCK_SOURCE", raising=False)
    assert Settings().enable_mock_source is False


def test_frame_ancestors_cannot_add_a_directive(monkeypatch) -> None:
    monkeypatch.setenv("CLAFOUTIS_FRAME_ANCESTORS", "'self'; script-src *")
    with pytest.raises(ValidationError):
        Settings()


def test_serve_frontend_accepts_descriptive_value(monkeypatch) -> None:
    """Frontend serving flag should tolerate descriptive values and keep default-safe behavior."""

    monkeypatch.setenv("CLAFOUTIS_SERVE_FRONTEND", "Serve the built frontend from the backend")

    loaded = Settings()

    assert loaded.serve_frontend is True
