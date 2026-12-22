"""Models of a research corpus: searches, items found, decisions."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

DecisionStatus = Literal["retained", "excluded"]
DecisionFilter = Literal["retained", "excluded", "undecided"]
OutcomeStatus = Literal["ok", "degraded", "error", "not_queried"]
ExportFormat = Literal["csv", "json"]


class CorpusSummary(BaseModel):
    """A corpus and its progress."""

    name: str
    question: str
    created_at: str
    searches: int
    items: int
    retained: int
    excluded: int
    undecided: int


class CorpusesResponse(BaseModel):
    """Every corpus of this installation."""

    corpora: list[CorpusSummary] = Field(default_factory=list)


class SourceOutcome(BaseModel):
    """What one source answered to one search.

    ``not_queried`` and ``error`` say nothing about what the source holds.
    """

    source: str
    status: OutcomeStatus
    total: int | None = Field(default=None, description="Results announced by the source.")
    received: int = 0
    complete: bool = Field(
        default=False, description="True when every announced result was received."
    )
    error: str | None = None


class CorpusDecision(BaseModel):
    """Decision of the researcher about an item. The latest one applies."""

    status: DecisionStatus
    reason: str
    decided_at: str


class CorpusItem(BaseModel):
    """An item found by at least one search of the corpus, as last seen."""

    id: str
    source: str
    title: str
    subtitle: str | None = None
    creators: list[str] = Field(default_factory=list)
    date_display: str | None = None
    institution: str | None = None
    object_type: str = "other"
    rights: str | None = None
    license: str | None = None
    record_url: str | None = None
    manifest_url: str | None = Field(default=None, description="Announced, not checked.")
    found_by: list[int] = Field(default_factory=list, description="Searches that returned it.")
    same_object: list[str] = Field(
        default_factory=list,
        description=(
            "Other items of the corpus with the same manifest: the same digitised object."
            " A decision applies to one item only."
        ),
    )
    decision: CorpusDecision | None = None


class CorpusSearch(BaseModel):
    """A search as it was run."""

    id: int
    query: str
    page: int
    page_size: int
    executed_at: str
    replay_of: int | None = None
    outcomes: list[SourceOutcome] = Field(default_factory=list)


class CorpusSearchResult(BaseModel):
    """Result of a search just added to a corpus."""

    search: CorpusSearch
    new_items: int = Field(description="Items that no earlier search of the corpus had found.")
    items: list[CorpusItem] = Field(default_factory=list)


class CorpusView(BaseModel):
    """State of a corpus, with one page of its items."""

    summary: CorpusSummary
    searches: list[CorpusSearch] = Field(default_factory=list)
    matching_items: int
    items: list[CorpusItem] = Field(default_factory=list)


class ItemChange(BaseModel):
    """Fields of an item that differ between two searches."""

    id: str
    title: str
    fields: dict[str, tuple[object, object]] = Field(description="Field: [before, after].")


class SourceComparison(BaseModel):
    """What changed in one source between two runs of the same search.

    ``conclusive`` is True when both runs received every result: only then does an
    absence mean that the source no longer returns the item. Otherwise the item
    may only have moved to another page.
    """

    source: str
    comparable: bool
    conclusive: bool = False
    reason: str | None = None
    total_before: int | None = None
    total_after: int | None = None
    appeared: list[CorpusItem] = Field(default_factory=list)
    absent: list[CorpusItem] = Field(default_factory=list)
    changed: list[ItemChange] = Field(default_factory=list)


class CorpusComparison(BaseModel):
    """Comparison of a search with an earlier run of it."""

    before: CorpusSearch
    after: CorpusSearch
    sources: list[SourceComparison] = Field(default_factory=list)


class CorpusDecisionsResponse(BaseModel):
    """Outcome of recorded decisions."""

    recorded: int
    summary: CorpusSummary


class CorpusExport(BaseModel):
    """File written by an export, next to the corpus database."""

    path: str
    format: ExportFormat
    items: int
