"""Generic connector finding IIIF manifests from arbitrary URLs."""

from __future__ import annotations

import asyncio
from urllib.parse import parse_qs, urlsplit

from app.connectors.base import BaseConnector
from app.models.normalized_item import NormalizedItem
from app.models.search_models import SearchResponse
from app.models.source_models import SourceCapabilities
from app.utils.manifest_verifier import ManifestVerifier

_NOTICE_SUFFIXES = ("/manifest", "/manifest.json", "/iiif/manifest", "/iiif/manifest.json")
#: Parameters by which viewers and content-state links name a manifest.
_VIEWER_PARAMETERS = ("manifest", "iiif-content")


class ManifestByUrlConnector(BaseConnector):
    """Import-only connector that tries a URL, then common notice patterns.

    A guess is only returned once the server has confirmed it with a manifest.
    """

    name = "manifest_by_url"
    label = "Manifest by URL"
    source_type = "generic"

    def __init__(self, verifier: ManifestVerifier) -> None:
        self._verifier = verifier

    async def search(
        self,
        query: str,
        filters: dict[str, object],
        page: int,
        page_size: int,
    ) -> SearchResponse:
        """Return empty search results because this connector is import-only."""

        return SearchResponse(
            query=query,
            page=page,
            page_size=page_size,
            total_estimated=0,
            results=[],
            sources_used=[self.name],
            partial_failures=[],
            duration_ms=1,
        )

    async def get_item(self, source_item_id: str) -> NormalizedItem | None:
        """Return no item because this connector does not expose source IDs."""

        return None

    async def resolve_manifest(
        self,
        item: NormalizedItem | None = None,
        record_url: str | None = None,
    ) -> str | None:
        """Return the URL itself or a derived one, if it answers with a manifest.

        A URL that names itself a manifest is also returned when its server could
        not be asked: the reader's browser may be allowed where this server is not.
        """

        if not record_url:
            return None
        direct = self._viewer_target(record_url) or record_url
        check = await self._verifier.verify(direct)
        if check.status == "verified":
            return direct
        if self._names_a_manifest(direct):
            return direct if check.status == "unverified" else None

        guesses = self._notice_candidates(direct)
        checks = await asyncio.gather(*(self._verifier.verify(url) for url in guesses))
        return next((found.manifest_url for found in checks if found.status == "verified"), None)

    async def healthcheck(self) -> dict[str, str]:
        """Return healthy status: this connector depends on no service of its own."""

        return {"status": "ok"}

    async def capabilities(self) -> SourceCapabilities:
        """Declare capabilities for this connector."""

        return SourceCapabilities(search=False, get_item=False, resolve_manifest=True)

    @staticmethod
    def _viewer_target(url: str) -> str | None:
        """Return the manifest named in the query of a viewer link, if any."""

        parameters = parse_qs(urlsplit(url).query)
        for name in _VIEWER_PARAMETERS:
            for value in parameters.get(name, []):
                if value.startswith(("http://", "https://")):
                    return value
        return None

    @staticmethod
    def _names_a_manifest(url: str) -> bool:
        last_segment = urlsplit(url).path.rstrip("/").rpartition("/")[2].lower()
        return last_segment in ("manifest", "manifest.json")

    @staticmethod
    def _notice_candidates(url: str) -> list[str]:
        parts = urlsplit(url)
        path = parts.path.rstrip("/")
        return [
            parts._replace(path=f"{path}{suffix}", query="", fragment="").geturl()
            for suffix in _NOTICE_SUFFIXES
        ]
