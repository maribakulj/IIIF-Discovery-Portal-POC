"""Service responsible for manifest resolution through connectors."""

from app.connectors.registry import ConnectorRegistry
from app.models.manifest_models import ResolveManifestRequest, ResolveManifestResponse
from app.utils.errors import NotFoundError
from app.utils.manifest_verifier import ManifestVerifier


class ManifestResolver:
    """Find manifests through the source connectors, then check them."""

    def __init__(self, registry: ConnectorRegistry, verifier: ManifestVerifier) -> None:
        self._registry = registry
        self._verifier = verifier

    async def resolve(self, request: ResolveManifestRequest) -> ResolveManifestResponse:
        """Return the checked manifest of a source item."""

        if not self._registry.has(request.source):
            raise NotFoundError(f"Unknown source '{request.source}'")
        connector = self._registry.get(request.source)
        item = await connector.get_item(request.source_item_id)
        manifest_url = await connector.resolve_manifest(item=item, record_url=request.record_url)
        if manifest_url is None:
            message = "objet introuvable" if item is None else "la source n'annonce aucun manifeste"
            return ResolveManifestResponse(status="not_found", message=message)

        check = await self._verifier.verify(
            manifest_url, min_interval_seconds=connector.manifest_check_interval_seconds
        )
        if check.status == "invalid":
            return ResolveManifestResponse(status="not_found", message=check.message)
        return ResolveManifestResponse(
            manifest_url=manifest_url,
            status="resolved" if check.status == "verified" else "unverified",
            method="metadata" if item is not None else "record_url",
            canvas_count=check.canvas_count,
            message=check.message,
        )
