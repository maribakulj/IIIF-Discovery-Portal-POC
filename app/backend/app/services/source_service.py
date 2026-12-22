"""Service exposing source capabilities and health state."""

import asyncio
import logging

from app.config.settings import settings
from app.connectors.base import BaseConnector
from app.connectors.registry import ConnectorRegistry
from app.models.source_models import SourceCapabilities, SourceDescriptor, SourcesResponse
from app.utils.ttl_cache import TTLCache

logger = logging.getLogger(__name__)


class SourceService:
    """Provide data for ``/api/sources`` endpoint.

    Capabilities and healthcheck results are cached in-memory for the
    duration configured by ``capability_probe_cache_ttl_seconds``. A single
    instance must therefore serve every request of the process: that turns
    ``/api/sources`` and ``/api/health`` from N × remote calls per request
    into at most N calls per TTL window, which is critical for public demos
    where the sources page is often reloaded.
    """

    def __init__(self, registry: ConnectorRegistry) -> None:
        self._registry = registry
        ttl = float(settings.capability_probe_cache_ttl_seconds)
        self._capabilities_cache: TTLCache[str, SourceCapabilities] = TTLCache(ttl)
        self._health_cache: TTLCache[str, dict[str, str]] = TTLCache(ttl)

    async def list_sources(self) -> SourcesResponse:
        """Return registered sources with capabilities and health flags."""

        connectors = self._registry.list_connectors()
        results = await asyncio.gather(
            *(self._describe(connector) for connector in connectors)
        )
        return SourcesResponse(sources=list(results))

    async def health(self) -> dict[str, str]:
        """Return the status of every connector, from the same cache."""

        connectors = self._registry.list_connectors()
        reports = await asyncio.gather(*(self._health(connector) for connector in connectors))
        return {
            connector.name: report.get("status", "unknown")
            for connector, report in zip(connectors, reports, strict=True)
        }

    async def _health(self, connector: BaseConnector) -> dict[str, str]:
        async def check() -> dict[str, str]:
            try:
                return await asyncio.wait_for(
                    connector.healthcheck(), timeout=settings.request_timeout_seconds
                )
            except Exception as exc:  # noqa: BLE001 - one source must not break the listing
                logger.warning("Healthcheck failed for %s: %s", connector.name, type(exc).__name__)
                return {"status": "error", "reason": type(exc).__name__}

        report = await self._health_cache.get_or_compute(connector.name, check)
        if report.get("status") != "ok":
            # Do not keep calling a source broken once it has recovered.
            self._health_cache.invalidate(connector.name)
        return report

    async def _describe(self, connector: BaseConnector) -> SourceDescriptor:
        capabilities_task = self._capabilities_cache.get_or_compute(
            connector.name, connector.capabilities
        )
        capabilities, health = await asyncio.gather(capabilities_task, self._health(connector))
        return SourceDescriptor(
            name=connector.name,
            label=connector.label,
            source_type=connector.source_type,
            capabilities=capabilities,
            healthy=health.get("status") == "ok",
            notes=health.get("reason"),
        )
