"""Download and check IIIF Presentation manifests given by URL."""

from __future__ import annotations

import asyncio
import json
import logging
import time
from urllib.parse import urljoin, urlsplit

import httpx

from app.config.settings import settings
from app.models.manifest_models import ManifestCheck, ManifestStatus
from app.utils.error_sanitizer import sanitize_error_message
from app.utils.errors import BadRequestError
from app.utils.http_client import build_untrusted_client
from app.utils.ttl_cache import TTLCache
from app.utils.url_validation import validate_http_url_async

logger = logging.getLogger(__name__)

_MAX_REDIRECTS = 5
#: Seconds to leave between two downloads from a host that publishes a quota. The
#: BnF allows five manifests per minute, whichever source led to them.
_HOST_INTERVALS = {"openapi.bnf.fr": 13.4}
_ACCEPT = "application/ld+json, application/json;q=0.9, */*;q=0.1"


class _Inconclusive(Exception):
    """The server did not say whether the manifest exists."""


class _NotAManifest(Exception):
    """The server answered with something that is not a readable manifest."""


class ManifestVerifier:
    """Tell whether a URL really is a IIIF manifest that a viewer can display.

    Every redirect is validated again against the SSRF rules, the size and the
    duration of the download are bounded, and answers are cached. Inconclusive
    outcomes are not cached, so that the next attempt asks the server again.
    """

    def __init__(self) -> None:
        self._cache: TTLCache[str, ManifestCheck] = TTLCache(
            float(settings.manifest_check_cache_ttl_seconds)
        )
        self._next_request_at: dict[str, float] = {}

    async def verify(self, url: str) -> ManifestCheck:
        """Check ``url``, within the quota that its host publishes."""

        try:
            return await self._cache.get_or_compute(url, lambda: self._check(url))
        except _Inconclusive as reason:
            return self._outcome(url, "unverified", str(reason))

    async def _check(self, url: str) -> ManifestCheck:
        try:
            await validate_http_url_async(url)
            self._respect_interval(url)
            body = await asyncio.wait_for(
                self._download(url), timeout=settings.manifest_check_timeout_seconds
            )
            canvas_count, label = read_manifest(body)
        except TimeoutError as err:
            raise _Inconclusive("le serveur n'a pas répondu à temps") from err
        except httpx.HTTPError as err:
            logger.info("Manifest check failed for %s: %s", url, sanitize_error_message(err))
            raise _Inconclusive("le serveur du manifeste est injoignable") from err
        except (_NotAManifest, BadRequestError) as err:
            return self._outcome(url, "invalid", str(err))
        return ManifestCheck(
            manifest_url=url, status="verified", canvas_count=canvas_count, label=label
        )

    @staticmethod
    def _outcome(url: str, status: ManifestStatus, message: str) -> ManifestCheck:
        return ManifestCheck(manifest_url=url, status=status, message=message)

    def _respect_interval(self, url: str) -> None:
        """Refuse to ask a host again before the interval its quota requires."""

        host = urlsplit(url).hostname or ""
        now = time.monotonic()
        wait = self._next_request_at.get(host, 0.0) - now
        if wait > 0:
            raise _Inconclusive(f"quota du serveur atteint, réessayez dans {wait:.0f} s")
        if interval := _HOST_INTERVALS.get(host):
            self._next_request_at[host] = now + interval

    async def _download(self, url: str) -> bytes:
        async with build_untrusted_client() as client:
            for _ in range(_MAX_REDIRECTS + 1):
                async with client.stream("GET", url, headers={"Accept": _ACCEPT}) as response:
                    if response.has_redirect_location:
                        url = urljoin(url, response.headers["location"])
                        await validate_http_url_async(url)
                        continue
                    if response.status_code in (400, 404, 410):
                        raise _NotAManifest(f"aucun manifeste (HTTP {response.status_code})")
                    if not response.is_success:
                        raise _Inconclusive(
                            f"le serveur a refusé la vérification (HTTP {response.status_code})"
                        )
                    return await self._read_bounded(response)
        raise _NotAManifest("trop de redirections")

    @staticmethod
    async def _read_bounded(response: httpx.Response) -> bytes:
        chunks: list[bytes] = []
        size = 0
        async for chunk in response.aiter_bytes():
            size += len(chunk)
            if size > settings.manifest_check_max_bytes:
                raise _Inconclusive("manifeste trop volumineux pour être vérifié")
            chunks.append(chunk)
        return b"".join(chunks)


def read_manifest(body: bytes) -> tuple[int, str | None]:
    """Return the number of canvases and the label of a Presentation 2 or 3 manifest."""

    try:
        document = json.loads(body)
    except (ValueError, RecursionError) as err:
        raise _NotAManifest("la réponse n'est pas du JSON") from err
    if not isinstance(document, dict):
        raise _NotAManifest("la réponse n'est pas un manifeste IIIF")

    kind = str(document.get("type") or document.get("@type") or "")
    if kind == "Manifest":
        canvases = _canvases(document.get("items"), "Canvas")
    elif kind == "sc:Manifest":
        sequences = document.get("sequences")
        first = sequences[0] if isinstance(sequences, list) and sequences else None
        canvases = _canvases(first.get("canvases") if isinstance(first, dict) else None, "sc:Canvas")
    elif "Collection" in kind:
        raise _NotAManifest("l'adresse est celle d'une collection IIIF, pas d'un manifeste")
    else:
        raise _NotAManifest("la réponse n'est pas un manifeste IIIF")
    if canvases == 0:
        raise _NotAManifest("le manifeste ne contient aucune image")
    return canvases, _label(document.get("label"))


def _canvases(entries: object, kind: str) -> int:
    if not isinstance(entries, list):
        return 0
    return sum(
        1
        for entry in entries
        if isinstance(entry, dict) and (entry.get("type") or entry.get("@type")) == kind
    )


def _label(value: object) -> str | None:
    """First text of a v2 (string, list, ``@value``) or v3 (language map) label."""

    if isinstance(value, str):
        return value or None
    if isinstance(value, list):
        return next((text for entry in value if (text := _label(entry))), None)
    if isinstance(value, dict):
        if "@value" in value:
            return _label(value["@value"])
        return next((text for entry in value.values() if (text := _label(entry))), None)
    return None
