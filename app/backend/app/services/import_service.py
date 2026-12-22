"""Service for URL import and initial source detection."""

import logging

from app.connectors.base import BaseConnector
from app.connectors.registry import ConnectorRegistry
from app.models.import_models import ImportResponse
from app.models.normalized_item import NormalizedItem
from app.utils.error_sanitizer import sanitize_error_message
from app.utils.manifest_verifier import ManifestVerifier
from app.utils.url_validation import validate_http_url_async

logger = logging.getLogger(__name__)


class ImportService:
    """Handle import flow from URL to normalized item and manifest."""

    def __init__(self, registry: ConnectorRegistry, verifier: ManifestVerifier) -> None:
        self._registry = registry
        self._verifier = verifier

    async def import_url(self, url: str) -> ImportResponse:
        """Find the source of a URL and check the manifest it leads to.

        Institutions are asked before the generic connector: they only recognize
        their own addresses, whereas the generic one tries any.
        """

        safe_url = await validate_http_url_async(url.strip())
        connectors = sorted(
            self._registry.list_connectors(), key=lambda c: c.source_type == "generic"
        )
        for connector in connectors:
            item, item_problem = await self._find_item(connector, safe_url)
            manifest_url = await connector.resolve_manifest(item=item, record_url=safe_url)
            if item is None and manifest_url is None:
                continue
            return await self._describe(connector, safe_url, item, manifest_url, item_problem)
        return ImportResponse(
            record_url=safe_url, message="aucun manifeste IIIF trouvé à partir de cette adresse"
        )

    async def _find_item(
        self, connector: BaseConnector, url: str
    ) -> tuple[NormalizedItem | None, str | None]:
        """Return the item, or why the source could not give it.

        The manifest can often be found without the item, so a failing source
        does not stop the import.
        """

        try:
            return await connector.find_by_record_url(url), None
        except Exception as exc:  # noqa: BLE001 - any source failure is tolerated here
            message = sanitize_error_message(exc)
            logger.warning("Import: %s could not describe the item: %s", connector.name, message)
            return None, f"notice indisponible : {message}"

    async def _describe(
        self,
        connector: BaseConnector,
        url: str,
        item: NormalizedItem | None,
        manifest_url: str | None,
        item_problem: str | None,
    ) -> ImportResponse:
        response = ImportResponse(
            detected_source=connector.name, record_url=url, item=item, message=item_problem
        )
        if item is None and item_problem is None and (await connector.capabilities()).get_item:
            response.message = f"{connector.label} ne connaît pas cet objet"
            return response
        if manifest_url is None:
            response.message = item_problem or "la source n'annonce aucun manifeste pour cet objet"
            return response
        check = await self._verifier.verify(
            manifest_url, min_interval_seconds=connector.manifest_check_interval_seconds
        )
        response.manifest_status = check.status
        response.canvas_count = check.canvas_count
        response.message = check.message or item_problem
        if check.status != "invalid":
            response.manifest_url = manifest_url
        return response
