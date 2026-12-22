"""Abstract connector interface for all external sources."""

from __future__ import annotations

import time
from abc import ABC, abstractmethod

from app.models.normalized_item import NormalizedItem
from app.models.search_models import PartialFailure, SearchResponse
from app.models.source_models import SourceCapabilities


class BaseConnector(ABC):
    """Common contract implemented by every source connector.

    A connector that cannot reach its source raises an exception, preferably
    :class:`~app.utils.errors.UpstreamError`. The orchestrator turns it into a
    partial failure: substitute data must never be returned instead.
    """

    name: str
    label: str
    source_type: str

    #: Seconds to leave between two manifest downloads from this source, when it
    #: publishes a quota.
    manifest_check_interval_seconds: float = 0.0

    @abstractmethod
    async def search(
        self,
        query: str,
        filters: dict[str, object],
        page: int,
        page_size: int,
    ) -> SearchResponse:
        """Execute source search and return normalized results."""

    @abstractmethod
    async def get_item(self, source_item_id: str) -> NormalizedItem | None:
        """Get a single normalized item by source-specific identifier."""

    @abstractmethod
    async def resolve_manifest(
        self,
        item: NormalizedItem | None = None,
        record_url: str | None = None,
    ) -> str | None:
        """Return the manifest URL announced by, or derived from, the source.

        URLs of other sites must be ignored (``None``). Whether the manifest
        really exists is checked afterwards by the calling service.
        """

    @abstractmethod
    async def healthcheck(self) -> dict[str, str]:
        """Check connector health and return a compact status report."""

    @abstractmethod
    async def capabilities(self) -> SourceCapabilities:
        """Declare static connector capabilities."""

    async def find_by_record_url(self, record_url: str) -> NormalizedItem | None:
        """Return the item a record URL designates, if it belongs to this source.

        Default: the connector does not index record URLs.
        """

        return None

    def _build_search_response(
        self,
        *,
        query: str,
        page: int,
        page_size: int,
        items: list[NormalizedItem],
        total: int,
        has_next_page: bool,
        start_time: float,
        partial_failures: list[PartialFailure] | None = None,
    ) -> SearchResponse:
        """Build the response for one page, with the total announced by the source."""

        return SearchResponse(
            query=query,
            page=page,
            page_size=page_size,
            total_estimated=total,
            has_next_page=has_next_page,
            results=items,
            sources_used=[self.name],
            partial_failures=partial_failures or [],
            duration_ms=int((time.perf_counter() - start_time) * 1000),
        )

    @staticmethod
    def _rank_score(index: int) -> float:
        """Score reflecting only the rank given by the source, best first."""

        return max(0.0, 1.0 - (index * 0.01))
