"""Application settings loaded from environment variables."""

import re
from collections.abc import Mapping
from typing import Any

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_TRUTHY_TOKENS = {"1", "true", "yes", "on", "enable", "enabled"}
_FALSY_TOKENS = {"0", "false", "no", "off", "disable", "disabled"}


def _parse_bool_with_fallback(value: Any, default: bool) -> bool:
    """Parse permissive boolean-like values and fall back to default when ambiguous."""

    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    if not isinstance(value, str):
        return default

    normalized = value.strip().lower()
    if normalized in _TRUTHY_TOKENS:
        return True
    if normalized in _FALSY_TOKENS:
        return False

    tokens = re.findall(r"[a-z0-9]+", normalized)
    has_truthy = any(token in _TRUTHY_TOKENS for token in tokens)
    has_falsy = any(token in _FALSY_TOKENS for token in tokens)

    if has_truthy and not has_falsy:
        return True
    if has_falsy and not has_truthy:
        return False

    return default


class Settings(BaseSettings):
    """Runtime settings for the backend application."""

    app_name: str = "Clafoutis Backend"
    app_version: str = "0.1.0"
    debug: bool = False
    request_timeout_seconds: float = Field(default=8.0, gt=0)
    cors_allow_origins: list[str] = Field(default_factory=lambda: ["http://localhost:5173"])
    serve_frontend: bool = True
    frontend_dist_dir: str = "app/frontend/dist"
    max_request_body_bytes: int = Field(default=64 * 1024, gt=0)

    # Remote sources. A failing source is reported as a partial failure; no
    # substitute data is ever served in its place.
    gallica_api_base_url: str = "https://openapi.bnf.fr"
    bodleian_api_base_url: str = "https://digital.bodleian.ox.ac.uk"
    europeana_api_base_url: str = "https://api.europeana.eu/record/v2/search.json"
    europeana_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("CLAFOUTIS_EUROPEANA_API_KEY", "EUROPEANA_API_KEY"),
    )
    search_cache_ttl_seconds: int = Field(default=600, ge=0)

    # Fictional in-memory source, for local development and tests only.
    enable_mock_source: bool = False

    # IIIF manifest verification (import, resolve-manifest)
    manifest_check_timeout_seconds: float = Field(default=15.0, gt=0)
    manifest_check_max_bytes: int = Field(default=16 * 1024 * 1024, gt=0)
    manifest_check_cache_ttl_seconds: int = Field(default=900, ge=0)

    # Public address of the web UI, used to build shareable reader links
    # (e.g. https://my-space.hf.space). Links are relative when empty.
    public_base_url: str = ""

    # CSP sources allowed to embed the UI in a frame, separated by spaces.
    # Hugging Face displays every Space in one.
    frame_ancestors: str = "'self' https://huggingface.co"

    # MCP over HTTP. A non-local deployment must name the hosts it answers to.
    mcp_host: str = "127.0.0.1"
    mcp_port: int = Field(default=8765, ge=0, le=65535)
    mcp_allowed_hosts: str = ""  # comma-separated, e.g. "mcp.example.org"
    mcp_allowed_origins: str = ""  # comma-separated, for browser clients

    # Research corpora (MCP). Path of the SQLite file; empty disables them. They
    # have no access control: enable them on a personal, local server only.
    corpus_path: str = ""
    # A corpus search waits for a quota rather than recording an avoidable failure.
    corpus_search_timeout_seconds: float = Field(default=45.0, gt=0)

    # Health and capabilities of the sources (/api/sources, /api/health)
    source_status_cache_ttl_seconds: int = Field(default=300, ge=0)

    @field_validator(
        "debug",
        "serve_frontend",
        "enable_mock_source",
        mode="before",
    )
    @classmethod
    def normalize_bool_env_values(cls, value: object, info):
        """Normalize permissive boolean-like environment values for robust deployments."""

        default = cls.model_fields[info.field_name].default
        return _parse_bool_with_fallback(value, default)

    @field_validator("frame_ancestors")
    @classmethod
    def reject_header_injection(cls, value: str) -> str:
        """Keep the value inside its own CSP directive."""

        if any(char in value for char in ";,\r\n"):
            raise ValueError("frame_ancestors must be CSP sources separated by spaces")
        return value.strip() or "'none'"

    model_config = SettingsConfigDict(env_prefix="CLAFOUTIS_", extra="ignore")


_OBSOLETE_VARIABLES = {
    "CLAFOUTIS_GALLICA_USE_FIXTURES": "fixture data has been removed",
    "CLAFOUTIS_BODLEIAN_USE_FIXTURES": "fixture data has been removed",
    "CLAFOUTIS_EUROPEANA_USE_FIXTURES": "fixture data has been removed",
    "CLAFOUTIS_GALLICA_SRU_BASE_URL": "use CLAFOUTIS_GALLICA_API_BASE_URL",
    "CLAFOUTIS_CAPABILITY_PROBE_CACHE_TTL_SECONDS": "use CLAFOUTIS_SOURCE_STATUS_CACHE_TTL_SECONDS",
}


def obsolete_environment_warnings(environ: Mapping[str, str]) -> list[str]:
    """Explain which variables of a previous version are set but no longer read.

    ``HF_TOKEN`` is only reported when no Europeana key is configured: it is a
    legitimate variable for other uses and its value is never read here.
    """

    messages = [
        f"{name} is ignored: {reason}"
        for name, reason in _OBSOLETE_VARIABLES.items()
        if name in environ
    ]
    has_key = environ.get("CLAFOUTIS_EUROPEANA_API_KEY") or environ.get("EUROPEANA_API_KEY")
    if "HF_TOKEN" in environ and not has_key:
        messages.append(
            "HF_TOKEN is no longer read as the Europeana key: set CLAFOUTIS_EUROPEANA_API_KEY"
        )
    return messages


settings = Settings()
