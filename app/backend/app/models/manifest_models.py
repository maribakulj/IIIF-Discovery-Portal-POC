"""Models for manifest resolution and verification."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

ManifestStatus = Literal["verified", "unverified", "invalid"]


class ManifestCheck(BaseModel):
    """Outcome of downloading a URL that is supposed to be a IIIF manifest.

    - ``verified``: a Presentation 2 or 3 manifest with at least one canvas;
    - ``unverified``: the server could not be asked (timeout, refusal, quota);
    - ``invalid``: the server answered, and it is not a readable manifest.
    """

    manifest_url: str
    status: ManifestStatus
    canvas_count: int | None = None
    label: str | None = None
    message: str | None = None


class ResolveManifestRequest(BaseModel):
    """Input payload for manifest resolution."""

    model_config = ConfigDict(extra="forbid")

    source: str = Field(min_length=1)
    source_item_id: str = Field(min_length=1)
    record_url: str | None = None


class ResolveManifestResponse(BaseModel):
    """Output payload for manifest resolution.

    ``resolved`` means the manifest was downloaded and checked. ``unverified``
    gives a plausible URL that could not be checked. ``not_found`` gives none.
    """

    manifest_url: str | None = None
    status: Literal["resolved", "unverified", "not_found"]
    method: str | None = None
    canvas_count: int | None = None
    message: str | None = None


class OpenInMiradorRequest(BaseModel):
    """Input payload for ``/api/open`` — open manifests in a Mirador workspace."""

    model_config = ConfigDict(extra="forbid")

    manifest_urls: list[str] = Field(min_length=1, max_length=16)
    workspace: str = "default"


class MiradorWorkspaceState(BaseModel):
    """Compact Mirador-compatible workspace state returned by ``/api/open``."""

    windows: list[dict[str, str]]
    catalog: list[dict[str, str]]
    workspace: dict[str, object]


class OpenInMiradorResponse(BaseModel):
    """Output payload for ``/api/open``."""

    manifest_urls: list[str]
    reader_url: str = Field(
        description=(
            "Link opening these manifests in the web reader. Relative to the web UI "
            "when the server does not know its public address."
        )
    )
    mirador_state: MiradorWorkspaceState
