"""Dependency providers for API routes."""

from functools import lru_cache
from pathlib import Path

from app.config.settings import settings
from app.connectors.bodleian import BodleianConnector
from app.connectors.europeana import EuropeanaConnector
from app.connectors.gallica import GallicaConnector
from app.connectors.manifest_by_url_connector import ManifestByUrlConnector
from app.connectors.mock_connector import MockConnector
from app.connectors.registry import ConnectorRegistry
from app.services.corpus_service import CorpusService
from app.services.import_service import ImportService
from app.services.item_service import ItemService
from app.services.manifest_resolver import ManifestResolver
from app.services.reader_service import ReaderService
from app.services.search_orchestrator import SearchOrchestrator
from app.services.source_service import SourceService
from app.utils.manifest_verifier import ManifestVerifier


@lru_cache(maxsize=1)
def get_manifest_verifier() -> ManifestVerifier:
    """Return the process-wide verifier, whose cache every service shares."""

    return ManifestVerifier()


@lru_cache(maxsize=1)
def get_registry() -> ConnectorRegistry:
    """Create and cache connector registry with all connectors."""

    registry = ConnectorRegistry()
    if settings.enable_mock_source:
        registry.register(MockConnector())
    registry.register(GallicaConnector())
    registry.register(EuropeanaConnector())
    registry.register(BodleianConnector())
    registry.register(ManifestByUrlConnector(get_manifest_verifier()))
    return registry


def get_search_orchestrator() -> SearchOrchestrator:
    """Return orchestrator instance wired with connector registry."""

    return SearchOrchestrator(get_registry())


@lru_cache(maxsize=1)
def get_source_service() -> SourceService:
    """Return the process-wide source service, which caches health checks."""

    return SourceService(get_registry())


def get_item_service() -> ItemService:
    """Return item service instance."""

    return ItemService(get_registry())


def get_manifest_resolver() -> ManifestResolver:
    """Return manifest resolver instance."""

    return ManifestResolver(get_registry(), get_manifest_verifier())


def get_import_service() -> ImportService:
    """Return import service instance."""

    return ImportService(get_registry(), get_manifest_verifier())


def get_reader_service() -> ReaderService:
    """Return reader service instance."""

    return ReaderService()


def get_corpus_service() -> CorpusService | None:
    """Return the corpus service, or None when no database is configured."""

    if not settings.corpus_path.strip():
        return None
    return CorpusService(get_registry(), Path(settings.corpus_path.strip()).expanduser())
