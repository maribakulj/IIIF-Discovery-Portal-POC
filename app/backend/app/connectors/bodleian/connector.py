"""Digital Bodleian connector (https://digital.bodleian.ox.ac.uk)."""

from __future__ import annotations

import asyncio
import html
import re
import time
from typing import Any
from urllib.parse import urlsplit

from app.config.settings import settings
from app.connectors.base import BaseConnector
from app.models.normalized_item import NormalizedItem
from app.models.search_models import SearchResponse
from app.models.source_models import SourceCapabilities
from app.utils.errors import UpstreamError
from app.utils.http_client import fetch_json
from app.utils.ids import make_global_id
from app.utils.languages import normalize_languages

_UUID = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"
_UUID_RE = re.compile(_UUID)
_RECORD_PATH_RE = re.compile(rf"/objects/({_UUID})(?:/.*)?")
_MANIFEST_PATH_RE = re.compile(rf"/iiif/manifest/({_UUID})\.json")
_TAG_RE = re.compile(r"<[^>]+>")


class BodleianConnector(BaseConnector):
    """Search and read the objects published by Digital Bodleian."""

    name = "bodleian"
    label = "Bodleian Libraries"
    source_type = "institution"

    _INSTITUTION = "Bodleian Libraries"
    _RECORD_HOST = "digital.bodleian.ox.ac.uk"
    _MANIFEST_HOST = "iiif.bodleian.ox.ac.uk"
    #: The service ignores any page size and always returns 20 members.
    _SOURCE_PAGE_SIZE = 20

    async def search(
        self,
        query: str,
        filters: dict[str, object],
        page: int,
        page_size: int,
    ) -> SearchResponse:
        """Search the catalogue, reading as many source pages as the window spans."""

        start_time = time.perf_counter()
        offset = (page - 1) * page_size
        first = offset // self._SOURCE_PAGE_SIZE + 1
        last = (offset + page_size - 1) // self._SOURCE_PAGE_SIZE + 1

        # Page 1 always exists and gives the total; a page beyond the last one is
        # answered with HTTP 400, so the others are only requested if they exist.
        total, members = await self._fetch_page(query, 1)
        page_count = -(-total // self._SOURCE_PAGE_SIZE)
        wanted = range(max(first, 2), min(last, page_count) + 1)
        others = await asyncio.gather(*(self._fetch_page(query, number) for number in wanted))
        window = (members if first == 1 else []) + [m for _, page_ in others for m in page_]
        skip = offset - (first - 1) * self._SOURCE_PAGE_SIZE
        items = [
            self._map_member(member, index)
            for index, member in enumerate(window[skip : skip + page_size])
        ]
        return self._build_search_response(
            query=query,
            page=page,
            page_size=page_size,
            items=items,
            total=total,
            has_next_page=offset + page_size < total,
            start_time=start_time,
        )

    async def get_item(self, source_item_id: str) -> NormalizedItem | None:
        """Return the object with this UUID, or None when it does not exist."""

        if not _UUID_RE.fullmatch(source_item_id):
            return None
        record = await fetch_json(f"{settings.bodleian_api_base_url}/objects/{source_item_id}/")
        if record is None:
            return None
        if record.get("type") != "Object":
            raise UpstreamError("unexpected Bodleian object payload")
        return self._map_object(source_item_id, record)

    async def resolve_manifest(
        self,
        item: NormalizedItem | None = None,
        record_url: str | None = None,
    ) -> str | None:
        """Return the manifest of an item or of a Bodleian URL."""

        if item and item.manifest_url:
            return item.manifest_url
        object_id = self._object_id(record_url)
        return self._manifest_url(object_id) if object_id else None

    async def find_by_record_url(self, record_url: str) -> NormalizedItem | None:
        """Return the object that a Bodleian record or manifest URL designates."""

        object_id = self._object_id(record_url)
        return await self.get_item(object_id) if object_id else None

    async def healthcheck(self) -> dict[str, str]:
        """Run a small search, which is the operation users depend on."""

        try:
            await self._fetch_page("bible", 1)
        except Exception as exc:  # noqa: BLE001 - any failure means "not healthy"
            return {"status": "error", "reason": type(exc).__name__}
        return {"status": "ok"}

    async def capabilities(self) -> SourceCapabilities:
        """Declare static connector capabilities."""

        return SourceCapabilities(search=True, get_item=True, resolve_manifest=True)

    async def _fetch_page(self, query: str, number: int) -> tuple[int, list[dict[str, Any]]]:
        """Return the total number of results and the members of one source page."""

        params: dict[str, str | int] = {"q": query}
        if number > 1:
            params["page"] = number
        data = await fetch_json(f"{settings.bodleian_api_base_url}/search/", params=params) or {}
        total = data.get("totalItems")
        if not isinstance(total, int):
            raise UpstreamError("unexpected Bodleian search payload")
        members = data.get("member") or []
        return total, [member for member in members if isinstance(member, dict)]

    def _map_member(self, member: dict[str, Any], index: int) -> NormalizedItem:
        object_id = self._object_id(str(member.get("id")))
        if object_id is None:
            raise UpstreamError("Bodleian search result without an identifier")
        fields = member.get("displayFields") or {}
        shelfmark = self._clean(member.get("shelfmark"))
        title = next(iter(self._texts(fields, "title")), None)
        return self._item(
            object_id,
            title=title or shelfmark or "Sans titre",
            shelfmark=shelfmark if title else None,
            creators=self._texts(fields, "people"),
            date_display=next(iter(self._texts(fields, "dateStatement")), None),
            languages=normalize_languages(self._texts(fields, "languages")),
            description=next(iter(self._texts(fields, "snippet")), None),
            has_ocr=bool(member.get("textAvailable")),
            record=member,
            score=self._rank_score(index),
        )

    def _map_object(self, object_id: str, record: dict[str, Any]) -> NormalizedItem:
        """Map the detail payload, which has no separate title, people or date."""

        shelfmark = self._clean(record.get("shelfmark"))
        title = self._clean(record.get("description"))
        return self._item(
            object_id,
            title=title or shelfmark or "Sans titre",
            shelfmark=shelfmark if title else None,
            record=record,
            score=1.0,
            warnings=["partial_metadata"],
        )

    def _item(
        self,
        object_id: str,
        *,
        title: str,
        shelfmark: str | None,
        record: dict[str, Any],
        score: float,
        creators: list[str] | None = None,
        date_display: str | None = None,
        languages: list[str] | None = None,
        description: str | None = None,
        has_ocr: bool = False,
        warnings: list[str] | None = None,
    ) -> NormalizedItem:
        manifest_url = (record.get("manifest") or {}).get("id")
        thumbnails = record.get("thumbnail") or [{}]
        return NormalizedItem(
            id=make_global_id(self.name, object_id),
            source=self.name,
            source_label=self.label,
            source_item_id=object_id,
            title=title,
            subtitle=shelfmark,
            creators=creators or [],
            date_display=date_display,
            languages=languages or [],
            # The API does not say whether an object is a manuscript, a book…
            object_type="other",
            description=description,
            institution=self._INSTITUTION,
            thumbnail_url=thumbnails[0].get("id"),
            record_url=f"https://{self._RECORD_HOST}/objects/{object_id}/",
            manifest_url=manifest_url,
            has_iiif_manifest=manifest_url is not None,
            has_images=bool(record.get("surfaceCount")),
            has_ocr=has_ocr,
            availability="public",
            relevance_score=score,
            normalization_warnings=warnings or [],
        )

    @classmethod
    def _object_id(cls, url: str | None) -> str | None:
        """Return the UUID designated by a Bodleian URL, None for any other URL."""

        parts = urlsplit(url or "")
        patterns = {cls._RECORD_HOST: _RECORD_PATH_RE, cls._MANIFEST_HOST: _MANIFEST_PATH_RE}
        pattern = patterns.get(parts.hostname or "")
        match = pattern.fullmatch(parts.path) if pattern else None
        return match.group(1) if match else None

    @classmethod
    def _manifest_url(cls, object_id: str) -> str:
        return f"https://{cls._MANIFEST_HOST}/iiif/manifest/{object_id}.json"

    @classmethod
    def _texts(cls, fields: dict[str, Any], name: str) -> list[str]:
        values = fields.get(name) or []
        return [text for value in values if (text := cls._clean(value))]

    @staticmethod
    def _clean(value: object) -> str | None:
        """Remove the search highlighting tags and decode HTML entities."""

        if not isinstance(value, str):
            return None
        return html.unescape(_TAG_RE.sub("", value)).strip() or None
