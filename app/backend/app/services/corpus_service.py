"""Research corpora: documented searches, justified decisions, replay, export."""

from __future__ import annotations

import asyncio
import csv
import json
import re
from pathlib import Path

from app.config.settings import settings
from app.connectors.registry import ConnectorRegistry
from app.models.corpus_models import (
    CorpusComparison,
    CorpusDecisionsResponse,
    CorpusesResponse,
    CorpusExport,
    CorpusItem,
    CorpusSearch,
    CorpusSearchResult,
    CorpusSummary,
    CorpusView,
    DecisionFilter,
    DecisionStatus,
    ExportFormat,
    ItemChange,
    SourceComparison,
    SourceOutcome,
)
from app.models.normalized_item import NormalizedItem
from app.models.search_models import SearchRequest
from app.services.corpus_store import CorpusStore, corpus_item
from app.services.search_orchestrator import SearchOrchestrator
from app.utils.errors import BadRequestError, NotFoundError
from app.utils.exchange_log import Exchange, record_exchanges, utc_now

#: Fields computed by Clafoutis: a change there is not a change in the source.
_COMPUTED_FIELDS = {"relevance_score", "normalization_warnings"}
#: Characters that make a spreadsheet run a cell as a formula.
_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")
_CSV_FIELDS = (
    "id",
    "source",
    "title",
    "subtitle",
    "creators",
    "date_display",
    "institution",
    "object_type",
    "rights",
    "license",
    "record_url",
    "manifest_url",
)


class CorpusService:
    """Build a corpus that can be justified and replayed.

    Searches go through the same orchestrator as every other search, one source
    at a time, so that the outcome of each source is known separately.
    """

    #: Largest page that every source can serve in one answer.
    MAX_PAGE_SIZE = 50

    def __init__(self, registry: ConnectorRegistry, path: Path) -> None:
        self._registry = registry
        # A corpus keeps every record received and only points out the repetitions.
        self._orchestrator = SearchOrchestrator(
            registry,
            timeout_seconds=settings.corpus_search_timeout_seconds,
            deduplicate=False,
        )
        self._store = CorpusStore(path)

    async def create(self, name: str, question: str) -> CorpusSummary:
        """Create a corpus answering a research question."""

        return await asyncio.to_thread(
            self._store.create, _required(name, "name"), _required(question, "question")
        )

    async def list_all(self) -> CorpusesResponse:
        """Return every corpus."""

        return CorpusesResponse(corpora=await asyncio.to_thread(self._store.list_all))

    async def search(
        self,
        name: str,
        query: str,
        *,
        sources: list[str] | None = None,
        page: int = 1,
        page_size: int = 24,
    ) -> CorpusSearchResult:
        """Run a search and add it to the corpus with everything it returned."""

        await asyncio.to_thread(self._store.summary, name)
        return await self._run(
            name, _required(query, "query"), sources=sources, page=page, page_size=page_size
        )

    async def show(
        self,
        name: str,
        *,
        decision: DecisionFilter | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> CorpusView:
        """Return the state of a corpus and one page of its items."""

        if not 1 <= limit <= 200 or offset < 0:
            raise BadRequestError("limit must be between 1 and 200, and offset at least 0")
        summary, searches, items = await asyncio.gather(
            asyncio.to_thread(self._store.summary, name),
            asyncio.to_thread(self._store.searches, name),
            asyncio.to_thread(self._store.items, name),
        )
        if decision is not None:
            items = [item for item in items if _decision_of(item) == decision]
        return CorpusView(
            summary=summary,
            searches=searches,
            matching_items=len(items),
            items=items[offset : offset + limit],
        )

    async def decide(
        self, name: str, item_ids: list[str], status: DecisionStatus, reason: str
    ) -> CorpusDecisionsResponse:
        """Retain or exclude items, with the reason that will be exported."""

        if not item_ids:
            raise BadRequestError("item_ids must not be empty")
        summary = await asyncio.to_thread(
            self._store.decide, name, item_ids, status, _required(reason, "reason")
        )
        return CorpusDecisionsResponse(recorded=len(set(item_ids)), summary=summary)

    async def replay(self, name: str, search_id: int) -> CorpusComparison:
        """Run a search of the corpus again and compare the two answers."""

        searches = {s.id: s for s in await asyncio.to_thread(self._store.searches, name)}
        before = searches.get(search_id)
        if before is None:
            raise NotFoundError(f"Corpus '{name}' has no search {search_id}")
        queried = [o.source for o in before.outcomes if o.status != "not_queried"]
        after = (
            await self._run(
                name,
                before.query,
                sources=queried,
                page=before.page,
                page_size=before.page_size,
                replay_of=search_id,
            )
        ).search
        items_before, items_after = await asyncio.gather(
            asyncio.to_thread(self._store.search_items, before.id),
            asyncio.to_thread(self._store.search_items, after.id),
        )
        return CorpusComparison(
            before=before,
            after=after,
            sources=[
                _compare_source(source, before, after, items_before, items_after)
                for source in queried
            ],
        )

    async def export(self, name: str, file_format: ExportFormat) -> CorpusExport:
        """Write the corpus to a new file, next to the database.

        ``csv`` lists the items with their decision; ``json`` adds the searches,
        the outcome of each source, the requests sent and the past decisions.
        """

        summary, searches, items, journal = await asyncio.gather(
            asyncio.to_thread(self._store.summary, name),
            asyncio.to_thread(self._store.searches, name),
            asyncio.to_thread(self._store.items, name),
            asyncio.to_thread(self._store.journal, name),
        )
        exported_at = utc_now()
        slug = re.sub(r"[^\w-]+", "-", name).strip("-") or "corpus"
        stamp = re.sub(r"\D", "", exported_at[:19])
        path = self._store.path.parent / f"{slug}-{stamp}.{file_format}"
        if file_format == "csv":
            await asyncio.to_thread(_write_csv, path, items)
        else:
            document = {
                "exported_at": exported_at,
                "corpus": summary.model_dump(),
                "searches": [search.model_dump() for search in searches],
                "items": [item.model_dump() for item in items],
                **journal,
            }
            text = json.dumps(document, ensure_ascii=False, indent=2)
            await asyncio.to_thread(path.write_text, text, encoding="utf-8")
        return CorpusExport(path=str(path), format=file_format, items=len(items))

    async def _run(
        self,
        name: str,
        query: str,
        *,
        sources: list[str] | None,
        page: int,
        page_size: int,
        replay_of: int | None = None,
    ) -> CorpusSearchResult:
        if page < 1 or not 1 <= page_size <= self.MAX_PAGE_SIZE:
            raise BadRequestError(f"page starts at 1; page_size goes up to {self.MAX_PAGE_SIZE}")
        searchable = [
            connector.name
            for connector in self._registry.list_connectors()
            if (await connector.capabilities()).search
        ]
        selected = searchable if sources is None else list(dict.fromkeys(sources))
        # A source that has been removed since the first run is reported as failing.
        unknown = [] if replay_of else [s for s in selected if s not in searchable]
        if unknown or not selected:
            raise BadRequestError(
                f"unknown sources: {', '.join(unknown) or '(none given)'};"
                f" available: {', '.join(searchable)}"
            )
        executed_at = utc_now()
        answers = await asyncio.gather(
            *(self._ask(source, query, page, page_size) for source in selected)
        )
        items = [item for _, found, _ in answers for item in found]
        search, new_items = await asyncio.to_thread(
            self._store.add_search,
            name,
            CorpusSearch(
                id=0,
                query=query,
                page=page,
                page_size=page_size,
                executed_at=executed_at,
                replay_of=replay_of,
                outcomes=[outcome for outcome, _, _ in answers]
                + [
                    SourceOutcome(source=source, status="not_queried")
                    for source in searchable
                    if source not in selected
                ],
            ),
            items,
            {outcome.source: exchanges for outcome, _, exchanges in answers},
        )
        stored = {item.id: item for item in await asyncio.to_thread(self._store.items, name)}
        return CorpusSearchResult(
            search=search, new_items=new_items, items=[stored[item.id] for item in items]
        )

    async def _ask(
        self, source: str, query: str, page: int, page_size: int
    ) -> tuple[SourceOutcome, list[NormalizedItem], list[Exchange]]:
        """Ask one source; return its outcome, its items and the raw exchanges."""

        with record_exchanges() as exchanges:
            response = await self._orchestrator.search(
                SearchRequest(query=query, sources=[source], page=page, page_size=page_size)
            )
        failures = response.partial_failures
        error = " ; ".join(failure.error or failure.status for failure in failures) or None
        if source not in response.sources_used:
            outcome = SourceOutcome(source=source, status="error", error=error)
        else:
            received = len(response.results)
            outcome = SourceOutcome(
                source=source,
                status="degraded" if failures else "ok",
                total=response.total_estimated,
                received=received,
                complete=page == 1 and not failures and not response.has_next_page,
                error=error,
            )
        return outcome, response.results, list(exchanges)


def _required(value: str, field: str) -> str:
    text = value.strip()
    if not text:
        raise BadRequestError(f"{field} must not be empty")
    return text


def _decision_of(item: CorpusItem) -> DecisionFilter:
    return item.decision.status if item.decision else "undecided"


def _compare_source(
    source: str,
    before: CorpusSearch,
    after: CorpusSearch,
    items_before: list[NormalizedItem],
    items_after: list[NormalizedItem],
) -> SourceComparison:
    """Compare what one source answered to two runs of a search."""

    first = next(o for o in before.outcomes if o.source == source)
    second = next(o for o in after.outcomes if o.source == source)
    failed = [
        f"search {search.id}: {outcome.error}"
        for search, outcome in ((before, first), (after, second))
        if outcome.status == "error"
    ]
    if failed:
        return SourceComparison(source=source, comparable=False, reason=" ; ".join(failed))
    old = {item.id: item for item in items_before if item.source == source}
    new = {item.id: item for item in items_after if item.source == source}
    changed = [
        ItemChange(id=item_id, title=new[item_id].title, fields=fields)
        for item_id in old.keys() & new.keys()
        if (fields := _changed_fields(old[item_id], new[item_id]))
    ]
    return SourceComparison(
        source=source,
        comparable=True,
        conclusive=first.complete and second.complete,
        total_before=first.total,
        total_after=second.total,
        appeared=[
            corpus_item(item, found_by=[after.id]) for key, item in new.items() if key not in old
        ],
        absent=[
            corpus_item(item, found_by=[before.id]) for key, item in old.items() if key not in new
        ],
        changed=sorted(changed, key=lambda change: change.id),
    )


def _changed_fields(
    before: NormalizedItem, after: NormalizedItem
) -> dict[str, tuple[object, object]]:
    old, new = before.model_dump(exclude=_COMPUTED_FIELDS), after.model_dump(exclude=_COMPUTED_FIELDS)
    return {field: (old[field], new[field]) for field in old if old[field] != new[field]}


def _write_csv(path: Path, items: list[CorpusItem]) -> None:
    """Write one row per item. The BOM makes spreadsheets read UTF-8."""

    with path.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow([*_CSV_FIELDS, "decision", "reason", "decided_at", "found_by", "same_object"])
        for item in items:
            values = item.model_dump()
            values["creators"] = " ; ".join(item.creators)
            decision = item.decision
            row = [
                *(values[field] for field in _CSV_FIELDS),
                _decision_of(item),
                decision.reason if decision else "",
                decision.decided_at if decision else "",
                " ".join(map(str, item.found_by)),
                " ".join(item.same_object),
            ]
            writer.writerow([_plain_cell(value) for value in row])


def _plain_cell(value: object) -> str:
    """Keep a spreadsheet from running the text of a source as a formula."""

    text = "" if value is None else str(value)
    return f"'{text}" if text.startswith(_FORMULA_PREFIXES) else text
