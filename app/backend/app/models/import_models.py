"""Models for import-by-URL endpoint."""

from pydantic import BaseModel, ConfigDict, Field

from app.models.manifest_models import ManifestStatus
from app.models.normalized_item import NormalizedItem


class ImportRequest(BaseModel):
    """Input payload for item import using a URL."""

    model_config = ConfigDict(extra="forbid")

    url: str = Field(min_length=1)


class ImportResponse(BaseModel):
    """Result of import URL analysis and manifest resolution.

    ``manifest_url`` is never set when ``manifest_status`` is ``invalid``.
    """

    detected_source: str | None = None
    record_url: str | None = None
    manifest_url: str | None = None
    manifest_status: ManifestStatus | None = None
    canvas_count: int | None = None
    message: str | None = None
    item: NormalizedItem | None = None
