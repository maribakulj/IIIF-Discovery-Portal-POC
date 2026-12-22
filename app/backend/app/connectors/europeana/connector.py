"""Europeana connector (Search API v2 and IIIF manifest service)."""

from __future__ import annotations

import re
import time
from typing import Any
from urllib.parse import unquote, urlsplit

from app.config.settings import settings
from app.connectors.base import BaseConnector
from app.models.normalized_item import NormalizedItem
from app.models.search_models import SearchResponse
from app.models.source_models import SourceCapabilities
from app.utils.errors import UpstreamError
from app.utils.holder_manifests import holder_manifest_url
from app.utils.http_client import fetch_json
from app.utils.ids import make_global_id
from app.utils.languages import normalize_languages

_RECORD_ID_RE = re.compile(r"/[A-Za-z0-9_]+/[A-Za-z0-9_\-]+")
_RECORD_PATH_RE = re.compile(r"(?:/[a-z]{2})?/item(/[A-Za-z0-9_]+/[A-Za-z0-9_\-]+)/?")
_MANIFEST_PATH_RE = re.compile(r"/presentation(/[A-Za-z0-9_]+/[A-Za-z0-9_\-]+)/manifest")


class EuropeanaConnector(BaseConnector):
    """Search the Europeana aggregation. Requires an API key."""

    name = "europeana"
    label = "Europeana"
    source_type = "aggregator"

    #: The API refuses to paginate beyond this rank without a cursor.
    _MAX_RANK = 1000

    async def search(
        self,
        query: str,
        filters: dict[str, object],
        page: int,
        page_size: int,
    ) -> SearchResponse:
        """Search records, within the first thousand that the API can paginate."""

        start_time = time.perf_counter()
        offset = (page - 1) * page_size
        rows = max(0, min(page_size, self._MAX_RANK - offset))
        total, records = await self._fetch(query, start=offset + 1 if rows else 1, rows=rows)
        return self._build_search_response(
            query=query,
            page=page,
            page_size=page_size,
            items=[self._map_record(record, index) for index, record in enumerate(records)],
            total=total,
            has_next_page=offset + page_size < min(total, self._MAX_RANK),
            start_time=start_time,
        )

    async def get_item(self, source_item_id: str) -> NormalizedItem | None:
        """Return the record with this Europeana id (``/dataset/record``)."""

        if not _RECORD_ID_RE.fullmatch(source_item_id):
            return None
        # The Record API uses another data model; searching by id returns the same
        # shape as a search, hence the same normalized item.
        _, records = await self._fetch(f'europeana_id:"{source_item_id}"', start=1, rows=1)
        return self._map_record(records[0], 0) if records else None

    async def resolve_manifest(
        self,
        item: NormalizedItem | None = None,
        record_url: str | None = None,
    ) -> str | None:
        """Return the manifest of an item or of a Europeana URL."""

        if item is not None:
            return item.manifest_url
        record_id = self._record_id(record_url)
        return self._manifest_url(record_id) if record_id else None

    async def find_by_record_url(self, record_url: str) -> NormalizedItem | None:
        """Return the record that a Europeana page or manifest URL designates."""

        record_id = self._record_id(record_url)
        return await self.get_item(record_id) if record_id else None

    async def healthcheck(self) -> dict[str, str]:
        """Check that a key is configured and accepted."""

        if not settings.europeana_api_key:
            return {"status": "error", "reason": "missing_api_key"}
        try:
            await self._fetch("bible", start=1, rows=0)
        except Exception as exc:  # noqa: BLE001 - any failure means "not healthy"
            return {"status": "error", "reason": type(exc).__name__}
        return {"status": "ok"}

    async def capabilities(self) -> SourceCapabilities:
        """Declare static connector capabilities."""

        return SourceCapabilities(search=True, get_item=True, resolve_manifest=True)

    async def _fetch(self, query: str, *, start: int, rows: int) -> tuple[int, list[dict[str, Any]]]:
        if not settings.europeana_api_key:
            raise UpstreamError("clé d'API Europeana absente (CLAFOUTIS_EUROPEANA_API_KEY)")
        params: dict[str, str | int] = {
            "wskey": settings.europeana_api_key,
            "query": query,
            "rows": rows,
            "start": start,
            "profile": "rich",
        }
        data = await fetch_json(settings.europeana_api_base_url, params=params) or {}
        if not isinstance(data.get("totalResults"), int):
            raise UpstreamError("unexpected Europeana search payload")
        records = data.get("items") or []
        return data["totalResults"], [record for record in records if isinstance(record, dict)]

    def _map_record(self, record: dict[str, Any], index: int) -> NormalizedItem:
        record_id = record.get("id")
        if not isinstance(record_id, str):
            raise UpstreamError("Europeana search result without an identifier")
        manifest_url = self._best_manifest(record, record_id)
        # Creators may be named, designated by the URI of an authority, or both.
        # The names given elsewhere in the record do not say who is a creator.
        declared = self._texts(record, "dcCreator")
        creators = [text for text in declared if not text.startswith(("http://", "https://"))]
        languages = self._texts(record, "dcLanguage") or self._texts(record, "language")
        return NormalizedItem(
            id=make_global_id(self.name, record_id),
            source=self.name,
            source_label=self.label,
            source_item_id=record_id,
            title=self._first(record, "title") or "Sans titre",
            creators=creators,
            date_display=self._date(record),
            languages=normalize_languages(languages),
            object_type="image" if self._first(record, "type") == "IMAGE" else "other",
            description=self._first(record, "dcDescription"),
            institution=self._first(record, "dataProvider"),
            license=self._first(record, "rights"),
            thumbnail_url=self._first(record, "edmPreview"),
            # "guid" is not used: it carries the API key as a tracking parameter.
            record_url=f"https://www.europeana.eu/item{record_id}",
            manifest_url=manifest_url,
            has_iiif_manifest=manifest_url is not None,
            has_images=manifest_url is not None,
            availability="public" if manifest_url else "unknown",
            relevance_score=self._rank_score(index),
            normalization_warnings=["creator_without_name"] if declared and not creators else [],
        )

    @classmethod
    def _best_manifest(cls, record: dict[str, Any], record_id: str) -> str | None:
        """Prefer the manifest of the holding library to the one of Europeana.

        Europeana only knows the images its provider declared, often a single one
        for a whole book. Without any (``edmIsShownBy``) its manifest is empty.
        """

        if not cls._first(record, "edmIsShownBy"):
            return None
        # One side of a disc is described with the address of the whole disc.
        if cls._first(record, "type") in ("TEXT", "IMAGE"):
            holder = holder_manifest_url(cls._first(record, "edmIsShownAt"))
            if holder is not None:
                return holder
        return cls._manifest_url(record_id)

    @staticmethod
    def _manifest_url(record_id: str) -> str:
        return f"https://iiif.europeana.eu/presentation{record_id}/manifest"

    @staticmethod
    def _record_id(url: str | None) -> str | None:
        """Return the record id designated by a Europeana URL, None for any other."""

        parts = urlsplit(url or "")
        patterns = {
            "www.europeana.eu": _RECORD_PATH_RE,
            "europeana.eu": _RECORD_PATH_RE,
            "iiif.europeana.eu": _MANIFEST_PATH_RE,
        }
        pattern = patterns.get(parts.hostname or "")
        match = pattern.fullmatch(unquote(parts.path)) if pattern else None
        return match.group(1) if match else None

    @classmethod
    def _date(cls, record: dict[str, Any]) -> str | None:
        """Pick a date of the object, never the date it entered Europeana."""

        for key in ("year", "dctermsIssued", "dcDate", "dcDateCreated"):
            if value := cls._first(record, key):
                return value
        for label in record.get("edmTimespanLabel") or []:
            if isinstance(label, dict) and label.get("def"):
                return str(label["def"])
        return None

    @staticmethod
    def _texts(record: dict[str, Any], key: str) -> list[str]:
        """Return the distinct non-empty texts of a field, whatever its shape."""

        value = record.get(key)
        values = value if isinstance(value, list) else [value]
        return list(dict.fromkeys(text.strip() for text in values if isinstance(text, str) and text.strip()))

    @classmethod
    def _first(cls, record: dict[str, Any], key: str) -> str | None:
        return next(iter(cls._texts(record, key)), None)
