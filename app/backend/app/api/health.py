"""Health endpoints."""

import time

from fastapi import APIRouter, Depends

from app.api.dependencies import get_source_service
from app.services.source_service import SourceService

router = APIRouter(tags=["health"])


@router.get("/health/ready")
async def ready() -> dict[str, str]:
    """Liveness/readiness probe for container orchestrators.

    This endpoint does NOT contact any external source. It is safe to poll
    every few seconds (Docker HEALTHCHECK, Kubernetes liveness/readiness)
    without triggering outbound traffic to Gallica/Bodleian/Europeana.
    """

    return {"status": "ok"}


@router.get("/health")
async def health(service: SourceService = Depends(get_source_service)) -> dict[str, object]:
    """Return backend health status with per-connector checks.

    The checks are cached with those of ``/api/sources``. Use ``/health/ready``
    for container healthchecks; this endpoint is for human monitoring.
    """

    start = time.perf_counter()
    connectors = await service.health()
    return {
        "status": "ok" if all(s == "ok" for s in connectors.values()) else "degraded",
        "connectors": connectors,
        "duration_ms": int((time.perf_counter() - start) * 1000),
    }
