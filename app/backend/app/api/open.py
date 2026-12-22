"""Open-in-Mirador endpoint."""

from fastapi import APIRouter, Depends

from app.api.dependencies import get_reader_service
from app.models.manifest_models import OpenInMiradorRequest, OpenInMiradorResponse
from app.services.reader_service import ReaderService

router = APIRouter(tags=["open"])


@router.post("/open", response_model=OpenInMiradorResponse)
async def open_in_mirador(
    payload: OpenInMiradorRequest,
    service: ReaderService = Depends(get_reader_service),
) -> OpenInMiradorResponse:
    """Validate manifest URLs and return a reader link with its Mirador state."""

    return await service.open(payload)
