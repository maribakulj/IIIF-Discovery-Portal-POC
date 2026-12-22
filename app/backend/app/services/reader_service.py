"""Service preparing a Mirador workspace, shared by the REST and MCP layers."""

from urllib.parse import urlencode

from app.config.settings import settings
from app.models.manifest_models import (
    MiradorWorkspaceState,
    OpenInMiradorRequest,
    OpenInMiradorResponse,
)
from app.utils.errors import BadRequestError
from app.utils.url_validation import validate_http_url_async


class ReaderService:
    """Turn manifest URLs into something a person can open."""

    async def open(self, request: OpenInMiradorRequest) -> OpenInMiradorResponse:
        """Validate and deduplicate the URLs, then build the reader link and state."""

        manifest_urls: list[str] = []
        for raw in dict.fromkeys(request.manifest_urls):
            try:
                manifest_urls.append(await validate_http_url_async(raw))
            except BadRequestError as err:
                raise BadRequestError(f"Invalid manifest URL '{raw}': {err}") from err

        windows = [{"manifestId": url} for url in manifest_urls]
        return OpenInMiradorResponse(
            manifest_urls=manifest_urls,
            reader_url=self._reader_url(manifest_urls),
            mirador_state=MiradorWorkspaceState(
                windows=windows,
                catalog=windows,
                workspace={
                    "id": request.workspace,
                    "viewingDirection": "left-to-right",
                    "showZoomControls": True,
                },
            ),
        )

    @staticmethod
    def _reader_url(manifest_urls: list[str]) -> str:
        query = urlencode([("manifest", url) for url in manifest_urls])
        return f"{settings.public_base_url.rstrip('/')}/reader?{query}"
