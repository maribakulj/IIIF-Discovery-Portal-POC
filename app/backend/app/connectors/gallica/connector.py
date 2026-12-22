"""Gallica connector, built on gallica-sdk.

The SDK owns the protocol (SRU, notices, ARKs, errors) and the pacing required by
the BnF quotas. This module only adapts it: asynchronous calls, a bounded wait,
a cache, and the mapping to the common schema.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import Mapping
from functools import cached_property
from typing import Any
from urllib.parse import urlsplit

import httpx
from gallica import (
    DublinCoreRecord,
    Gallica,
    GallicaError,
    GallicaGoneError,
    GallicaNotFoundError,
    SearchRecord,
    SearchResults,
    Transport,
    cql_quote,
    shared_rate_limiter,
)

from app.config.settings import settings
from app.connectors.base import BaseConnector
from app.models.normalized_item import NormalizedItem
from app.models.search_models import PartialFailure, SearchResponse
from app.models.source_models import SourceCapabilities
from app.utils.errors import UpstreamError
from app.utils.exchange_log import is_recording, log_exchange
from app.utils.ids import make_global_id
from app.utils.languages import normalize_languages
from app.utils.ttl_cache import TTLCache

_HOSTS = {"gallica.bnf.fr", "www.gallica.bnf.fr", "openapi.bnf.fr"}
#: A shelfmark follows the name of the holding library in ``dc:source``.
_HOLDER_RE = re.compile(r"[.,] ")
_OBJECT_TYPES = {
    "manuscrit": "manuscript",
    "monographie": "book",
    "carte": "map",
    "image": "image",
    "periodique": "newspaper",
    "fascicule": "newspaper",
}


_TOTAL_RE = re.compile(rb"<srw:numberOfRecords>(\d+)</srw:numberOfRecords>")
_NEXT_RE = re.compile(rb"<srw:nextRecordPosition>(\d+)</srw:nextRecordPosition>")


class _SearchTransport(Transport):
    """Transport that drops a next page announced beyond the last result.

    The service always answers ``startRecord + maximumRecords``, even when fewer
    results are left. The SDK takes it for a truncated page and refuses the last
    page of every search, hence every search with few results.
    """

    def get(
        self, url: str, *, params: Mapping[str, Any] | None = None, bucket: str = "default"
    ) -> httpx.Response:
        try:
            response = super().get(url, params=params, bucket=bucket)
        except GallicaError as err:
            log_exchange(
                str(httpx.URL(url, params=dict(params or {}))),
                status_code=getattr(err, "status_code", None),
                error=str(err),
            )
            raise
        log_exchange(str(response.url), status_code=response.status_code, body=response.content)
        total, following = _TOTAL_RE.search(response.content), _NEXT_RE.search(response.content)
        if total is None or following is None or int(following[1]) <= int(total[1]):
            return response
        return httpx.Response(
            response.status_code,
            content=_NEXT_RE.sub(b"", response.content),
            headers={"Content-Type": response.headers.get("Content-Type", "application/xml")},
            request=response.request,
        )


class GallicaConnector(BaseConnector):
    """Search and read the documents of Gallica (BnF and partner libraries)."""

    name = "gallica"
    label = "Gallica / BnF"
    source_type = "institution"

    #: The BnF allows five manifest requests per minute and per address.
    manifest_check_interval_seconds = 13.4

    #: Largest page the search service returns.
    _MAX_RECORDS = 50
    #: Part of the federated timeout kept for the answer itself.
    _ANSWER_SECONDS = 3.0
    #: A document that has been online for years, used by the health check.
    _HEALTHCHECK_ARK = "btv1b55002481n"

    def __init__(self) -> None:
        self._search_interval = shared_rate_limiter().intervals.get("search", 0.0)
        self._searches: TTLCache[tuple[str, int, int], SearchResults] = TTLCache(
            float(settings.search_cache_ttl_seconds), max_entries=256
        )
        self._next_search_at = 0.0

    @cached_property
    def _search_client(self) -> Gallica:
        """Client without retries: each attempt would wait for a new search slot,
        beyond the timeout of a federated search."""

        return self._build_client(_SearchTransport, retries=0)

    @cached_property
    def _client(self) -> Gallica:
        """Client for the notices, whose quota leaves room for a retry."""

        return self._build_client(Transport, retries=1)

    def _build_client(self, transport_class: type[Transport], *, retries: int) -> Gallica:
        # Both clients share the process-wide limiter of the SDK.
        transport = transport_class(
            timeout=settings.request_timeout_seconds,
            retries=retries,
            max_retry_wait=2.0,
            application="Clafoutis",
        )
        return Gallica(base_url=settings.gallica_api_base_url, transport=transport)

    async def search(
        self,
        query: str,
        filters: dict[str, object],
        page: int,
        page_size: int,
    ) -> SearchResponse:
        """Search the words of ``query`` in titles, authors and subjects."""

        start_time = time.perf_counter()
        offset = (page - 1) * page_size
        size = min(page_size, self._MAX_RECORDS)
        if is_recording():
            found = await self._fetch(query, offset + 1, size)
        else:
            found = await self._searches.get_or_compute(
                (query, offset + 1, size), lambda: self._fetch(query, offset + 1, size)
            )
        partial_failures = []
        if page_size > size and found.total > offset + size:
            partial_failures.append(
                PartialFailure(
                    source=self.name,
                    status="degraded",
                    error=f"Gallica renvoie au plus {size} résultats par page",
                )
            )
        if len(found) < min(size, max(0, found.total - offset)):
            partial_failures.append(
                PartialFailure(
                    source=self.name,
                    status="degraded",
                    error="Gallica a renvoyé une page incomplète",
                )
            )
        return self._build_search_response(
            query=query,
            page=page,
            page_size=page_size,
            items=[self._map_search_record(record, i) for i, record in enumerate(found)],
            total=found.total,
            has_next_page=offset + page_size < found.total,
            partial_failures=partial_failures,
            start_time=start_time,
        )

    async def get_item(self, source_item_id: str) -> NormalizedItem | None:
        """Return the document with this ARK, or None when it does not exist."""

        try:
            document = self._client.document(source_item_id)
        except ValueError:
            return None
        try:
            metadata = await asyncio.to_thread(document.metadata)
        except (GallicaNotFoundError, GallicaGoneError):
            return None
        except GallicaError as err:
            raise UpstreamError(f"Gallica : {err}") from err
        return self._item(
            ark=document.ark,
            fields=metadata.record,
            document_type=metadata.document_type,
            ocr_quality=metadata.ocr_quality,
            score=1.0,
        )

    async def resolve_manifest(
        self,
        item: NormalizedItem | None = None,
        record_url: str | None = None,
    ) -> str | None:
        """Return the manifest of an item or of a Gallica URL."""

        if item is not None:
            return item.manifest_url
        ark = self._ark_of_url(record_url)
        return self._manifest_url(ark) if ark else None

    async def find_by_record_url(self, record_url: str) -> NormalizedItem | None:
        """Return the document that a Gallica page, view or manifest URL designates."""

        ark = self._ark_of_url(record_url)
        return await self.get_item(ark) if ark else None

    async def healthcheck(self) -> dict[str, str]:
        """Read one notice: it proves the gateway answers without using up one of
        the ten searches allowed per minute."""

        try:
            await asyncio.to_thread(self._client.document(self._HEALTHCHECK_ARK).metadata)
        except Exception as exc:  # noqa: BLE001 - any failure means "not healthy"
            return {"status": "error", "reason": type(exc).__name__}
        return {"status": "ok"}

    async def capabilities(self) -> SourceCapabilities:
        """Declare static connector capabilities."""

        return SourceCapabilities(search=True, get_item=True, resolve_manifest=True)

    async def _fetch(self, query: str, start_record: int, size: int) -> SearchResults:
        self._reserve_search()
        words = cql_quote(query)
        cql = f"dc.title all {words} or dc.creator all {words} or dc.subject all {words}"
        try:
            return await asyncio.to_thread(
                self._search_client.search, cql, start_record=start_record, maximum_records=size
            )
        except GallicaError as err:
            raise UpstreamError(f"Gallica : {err}") from err

    def _reserve_search(self) -> None:
        """Refuse at once a search that the quota would delay beyond the timeout.

        The SDK spaces searches by itself, but it does so by blocking: requests
        would pile up in threads long after their caller has given up.
        """

        now = time.monotonic()
        slot = max(now, self._next_search_at)
        timeout = (
            settings.corpus_search_timeout_seconds
            if is_recording()
            else settings.request_timeout_seconds
        )
        if slot - now > timeout - self._ANSWER_SECONDS:
            raise UpstreamError(
                "Gallica : quota de recherches de la BnF atteint (10 par minute), "
                f"réessayez dans {slot - now:.0f} s"
            )
        self._next_search_at = slot + self._search_interval

    def _map_search_record(self, record: SearchRecord, index: int) -> NormalizedItem:
        score = self._rank_score(index)
        if record.ark is not None:
            return self._item(
                ark=record.ark,
                fields=record.dublin_core,
                document_type=record.document_type,
                ocr_quality=record.ocr_quality,
                score=score,
            )
        # A partner's record: the document is on another site, without a manifest here.
        address = record.link or next(iter(record.values("identifier")), None)
        if address is None:
            raise UpstreamError("Gallica search result without an identifier")
        return self._item(
            ark=None,
            address=address,
            fields=record.dublin_core,
            document_type=record.document_type,
            ocr_quality=None,
            score=score,
        )

    def _item(
        self,
        *,
        ark: str | None,
        fields: DublinCoreRecord,
        document_type: str | None,
        ocr_quality: float | None,
        score: float,
        address: str | None = None,
    ) -> NormalizedItem:
        item_id = f"ark:/12148/{ark}" if ark else str(address)
        record_url = f"https://gallica.bnf.fr/{item_id}" if ark else address
        holder, shelfmark = self._split_source(fields.first("source"))
        is_public = "domaine public" in fields.values("rights")
        return NormalizedItem(
            id=make_global_id(self.name, item_id),
            source=self.name,
            source_label=self.label,
            source_item_id=item_id,
            title=fields.title or "Sans titre",
            subtitle=shelfmark,
            creators=list(fields.values("creator")),
            date_display=fields.first("date"),
            languages=normalize_languages(fields.values("language")),
            object_type=self._object_type(document_type),
            description=fields.first("description"),
            institution=holder,
            rights=fields.first("rights"),
            thumbnail_url=self._client.routes.precomputed_image(ark, 1, "thumbnail") if ark else None,
            record_url=record_url if record_url and record_url.startswith("http") else None,
            manifest_url=self._manifest_url(ark) if ark else None,
            has_iiif_manifest=ark is not None,
            has_images=ark is not None,
            has_ocr=bool(ocr_quality),
            availability="public" if is_public else "unknown",
            relevance_score=score,
            normalization_warnings=[] if ark else ["external_document"],
        )

    @staticmethod
    def _split_source(source: str | None) -> tuple[str | None, str | None]:
        """Split ``dc:source`` into the holding library and the rest (shelfmark)."""

        if not source:
            return None, None
        holder, *rest = _HOLDER_RE.split(source, maxsplit=1)
        return holder.strip(), rest[0].strip() if rest else None

    @staticmethod
    def _object_type(document_type: str | None) -> str:
        """Map ``typedoc``, singular in notices and plural in search results."""

        name = (document_type or "").lower().removesuffix("s")
        return _OBJECT_TYPES.get(name, "other")

    @staticmethod
    def _manifest_url(ark: str) -> str:
        """Public address of the manifest, open to the browser of any reader (CORS)."""

        return f"https://openapi.bnf.fr/iiif/presentation/v3/ark:/12148/{ark}/manifest.json"

    def _ark_of_url(self, url: str | None) -> str | None:
        """Return the ARK designated by a Gallica URL, None for any other URL."""

        if (urlsplit(url or "").hostname or "") not in _HOSTS:
            return None
        try:
            return self._client.document(str(url)).ark
        except ValueError:
            return None
