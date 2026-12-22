"""SQLite storage of the research corpora.

The database is an append-only journal: searches, raw answers and decisions are
added, never modified. The current state is read from the latest entries.
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from app.models.corpus_models import (
    CorpusDecision,
    CorpusItem,
    CorpusSearch,
    CorpusSummary,
    DecisionStatus,
    SourceOutcome,
)
from app.models.normalized_item import NormalizedItem
from app.utils.errors import BadRequestError, NotFoundError
from app.utils.exchange_log import Exchange, utc_now

_SCHEMA_VERSION = 1
_SCHEMA = """
CREATE TABLE corpus (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, question TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE search (
    id INTEGER PRIMARY KEY AUTOINCREMENT, corpus_id INTEGER NOT NULL REFERENCES corpus(id),
    query TEXT NOT NULL, page INTEGER NOT NULL, page_size INTEGER NOT NULL,
    executed_at TEXT NOT NULL, replay_of INTEGER REFERENCES search(id)
);
CREATE TABLE outcome (
    search_id INTEGER NOT NULL REFERENCES search(id), source TEXT NOT NULL, payload TEXT NOT NULL,
    PRIMARY KEY (search_id, source)
);
CREATE TABLE exchange (
    id INTEGER PRIMARY KEY, search_id INTEGER NOT NULL REFERENCES search(id),
    source TEXT NOT NULL, url TEXT NOT NULL, received_at TEXT NOT NULL,
    status_code INTEGER, error TEXT, sha256 TEXT NOT NULL, body BLOB NOT NULL
);
CREATE TABLE hit (
    search_id INTEGER NOT NULL REFERENCES search(id), item_id TEXT NOT NULL,
    rank INTEGER NOT NULL, item TEXT NOT NULL,
    PRIMARY KEY (search_id, item_id)
);
CREATE TABLE decision (
    id INTEGER PRIMARY KEY, corpus_id INTEGER NOT NULL REFERENCES corpus(id),
    item_id TEXT NOT NULL, status TEXT NOT NULL, reason TEXT NOT NULL, decided_at TEXT NOT NULL
);
"""


class CorpusStore:
    """Read and extend the corpora kept in one SQLite file."""

    def __init__(self, path: Path) -> None:
        self.path = path

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        """Open the database and commit everything done in the block, or nothing."""

        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, isolation_level=None)
        connection.row_factory = sqlite3.Row
        try:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            try:
                self._prepare(connection)
                yield connection
            except BaseException:
                connection.execute("ROLLBACK")
                raise
            connection.execute("COMMIT")
        finally:
            connection.close()

    @staticmethod
    def _prepare(connection: sqlite3.Connection) -> None:
        version = connection.execute("PRAGMA user_version").fetchone()[0]
        if version == _SCHEMA_VERSION:
            return
        tables = connection.execute("SELECT count(*) FROM sqlite_master").fetchone()[0]
        if version != 0 or tables:
            raise BadRequestError("this file is not a corpus database of this version")
        for statement in _SCHEMA.split(";"):
            connection.execute(statement)
        connection.execute(f"PRAGMA user_version = {_SCHEMA_VERSION}")

    def create(self, name: str, question: str) -> CorpusSummary:
        """Create an empty corpus."""

        with self._transaction() as db:
            try:
                db.execute(
                    "INSERT INTO corpus (name, question, created_at) VALUES (?, ?, ?)",
                    (name, question, utc_now()),
                )
            except sqlite3.IntegrityError as err:
                raise BadRequestError(f"corpus '{name}' already exists") from err
            return self._summary(db, name)

    def list_all(self) -> list[CorpusSummary]:
        """Return every corpus, the oldest first."""

        with self._transaction() as db:
            rows = db.execute("SELECT name FROM corpus ORDER BY id").fetchall()
            return [self._summary(db, row["name"]) for row in rows]

    def summary(self, name: str) -> CorpusSummary:
        """Return one corpus."""

        with self._transaction() as db:
            return self._summary(db, name)

    def add_search(
        self,
        name: str,
        search: CorpusSearch,
        items: list[NormalizedItem],
        exchanges: dict[str, list[Exchange]],
    ) -> tuple[CorpusSearch, int]:
        """Append a search; return it with its id, and the number of new items."""

        with self._transaction() as db:
            corpus_id = self._corpus_id(db, name)
            known = self._item_ids(db, corpus_id)
            search_id = db.execute(
                "INSERT INTO search (corpus_id, query, page, page_size, executed_at, replay_of)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                (
                    corpus_id,
                    search.query,
                    search.page,
                    search.page_size,
                    search.executed_at,
                    search.replay_of,
                ),
            ).lastrowid
            db.executemany(
                "INSERT INTO outcome VALUES (?, ?, ?)",
                [(search_id, o.source, o.model_dump_json()) for o in search.outcomes],
            )
            db.executemany(
                "INSERT INTO exchange"
                " (search_id, source, url, received_at, status_code, error, sha256, body)"
                " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [
                    (
                        search_id,
                        source,
                        entry.url,
                        entry.received_at,
                        entry.status_code,
                        entry.error,
                        hashlib.sha256(entry.body).hexdigest(),
                        entry.body,
                    )
                    for source, entries in exchanges.items()
                    for entry in entries
                ],
            )
            db.executemany(
                "INSERT INTO hit VALUES (?, ?, ?, ?)",
                [
                    (search_id, item.id, rank, item.model_dump_json())
                    for rank, item in enumerate(items, start=1)
                ],
            )
            new_items = len({item.id for item in items} - known)
            return search.model_copy(update={"id": search_id}), new_items

    def searches(self, name: str) -> list[CorpusSearch]:
        """Return the searches of a corpus, the oldest first."""

        with self._transaction() as db:
            rows = db.execute(
                "SELECT * FROM search WHERE corpus_id = ? ORDER BY id", (self._corpus_id(db, name),)
            ).fetchall()
            return [self._search(db, row) for row in rows]

    def search_items(self, search_id: int) -> list[NormalizedItem]:
        """Return the items of one search as they were received."""

        with self._transaction() as db:
            rows = db.execute(
                "SELECT item FROM hit WHERE search_id = ? ORDER BY rank", (search_id,)
            )
            return [NormalizedItem.model_validate_json(row["item"]) for row in rows]

    def items(self, name: str) -> list[CorpusItem]:
        """Return every item of a corpus as last seen, with its latest decision."""

        with self._transaction() as db:
            corpus_id = self._corpus_id(db, name)
            decisions = {
                row["item_id"]: CorpusDecision(
                    status=row["status"], reason=row["reason"], decided_at=row["decided_at"]
                )
                for row in db.execute(
                    "SELECT * FROM decision WHERE corpus_id = ? ORDER BY id", (corpus_id,)
                )
            }
            latest: dict[str, str] = {}
            found_by: dict[str, list[int]] = {}
            for row in db.execute(
                "SELECT hit.* FROM hit JOIN search ON search.id = hit.search_id"
                " WHERE corpus_id = ? ORDER BY search_id, rank",
                (corpus_id,),
            ):
                latest[row["item_id"]] = row["item"]
                found_by.setdefault(row["item_id"], []).append(row["search_id"])
        items = {key: NormalizedItem.model_validate_json(payload) for key, payload in latest.items()}
        same_manifest: dict[str, list[str]] = {}
        for item_id, item in items.items():
            if item.manifest_url:
                same_manifest.setdefault(item.manifest_url, []).append(item_id)
        return [
            corpus_item(
                item,
                found_by=found_by[item_id],
                decision=decisions.get(item_id),
                same_object=[
                    other
                    for other in same_manifest.get(item.manifest_url or "", [])
                    if other != item_id
                ],
            )
            for item_id, item in items.items()
        ]

    def decide(
        self, name: str, item_ids: list[str], status: DecisionStatus, reason: str
    ) -> CorpusSummary:
        """Record one decision for several items, or none if one of them is unknown."""

        with self._transaction() as db:
            corpus_id = self._corpus_id(db, name)
            unknown = sorted(set(item_ids) - self._item_ids(db, corpus_id))
            if unknown:
                raise BadRequestError(
                    f"no search of '{name}' found {', '.join(unknown)}: nothing was recorded"
                )
            decided_at = utc_now()
            db.executemany(
                "INSERT INTO decision (corpus_id, item_id, status, reason, decided_at)"
                " VALUES (?, ?, ?, ?, ?)",
                [
                    (corpus_id, item_id, status, reason, decided_at)
                    for item_id in dict.fromkeys(item_ids)
                ],
            )
            return self._summary(db, name)

    def journal(self, name: str) -> dict[str, list[dict[str, object]]]:
        """Return every exchange (without its body) and every decision, in order."""

        with self._transaction() as db:
            corpus_id = self._corpus_id(db, name)
            exchanges = db.execute(
                "SELECT search_id, source, url, received_at, status_code, error, sha256,"
                " length(body) AS bytes FROM exchange JOIN search ON search.id = search_id"
                " WHERE corpus_id = ? ORDER BY exchange.id",
                (corpus_id,),
            ).fetchall()
            decisions = db.execute(
                "SELECT item_id, status, reason, decided_at FROM decision"
                " WHERE corpus_id = ? ORDER BY id",
                (corpus_id,),
            ).fetchall()
        return {
            "exchanges": [dict(row) for row in exchanges],
            "decisions": [dict(row) for row in decisions],
        }

    @staticmethod
    def _corpus_id(db: sqlite3.Connection, name: str) -> int:
        row = db.execute("SELECT id FROM corpus WHERE name = ?", (name,)).fetchone()
        if row is None:
            raise NotFoundError(f"Unknown corpus '{name}'")
        return int(row["id"])

    @staticmethod
    def _item_ids(db: sqlite3.Connection, corpus_id: int) -> set[str]:
        rows = db.execute(
            "SELECT DISTINCT item_id FROM hit JOIN search ON search.id = hit.search_id"
            " WHERE corpus_id = ?",
            (corpus_id,),
        )
        return {row["item_id"] for row in rows}

    @staticmethod
    def _search(db: sqlite3.Connection, row: sqlite3.Row) -> CorpusSearch:
        outcomes = db.execute(
            "SELECT payload FROM outcome WHERE search_id = ? ORDER BY source", (row["id"],)
        )
        return CorpusSearch(
            id=row["id"],
            query=row["query"],
            page=row["page"],
            page_size=row["page_size"],
            executed_at=row["executed_at"],
            replay_of=row["replay_of"],
            outcomes=[SourceOutcome.model_validate(json.loads(o["payload"])) for o in outcomes],
        )

    def _summary(self, db: sqlite3.Connection, name: str) -> CorpusSummary:
        corpus_id = self._corpus_id(db, name)
        row = db.execute("SELECT * FROM corpus WHERE id = ?", (corpus_id,)).fetchone()
        searches = db.execute(
            "SELECT count(*) FROM search WHERE corpus_id = ?", (corpus_id,)
        ).fetchone()[0]
        counts = {
            entry["status"]: entry["n"]
            for entry in db.execute(
                "SELECT status, count(*) AS n FROM decision WHERE id IN"
                " (SELECT max(id) FROM decision WHERE corpus_id = ? GROUP BY item_id)"
                " GROUP BY status",
                (corpus_id,),
            )
        }
        items = len(self._item_ids(db, corpus_id))
        retained, excluded = counts.get("retained", 0), counts.get("excluded", 0)
        return CorpusSummary(
            name=row["name"],
            question=row["question"],
            created_at=row["created_at"],
            searches=searches,
            items=items,
            retained=retained,
            excluded=excluded,
            undecided=items - retained - excluded,
        )


def corpus_item(
    item: NormalizedItem,
    *,
    found_by: list[int],
    decision: CorpusDecision | None = None,
    same_object: list[str] | None = None,
) -> CorpusItem:
    """Reduce a normalized item to what a corpus shows."""

    shared = CorpusItem.model_fields.keys() & NormalizedItem.model_fields.keys()
    return CorpusItem(
        **item.model_dump(include=set(shared)),
        found_by=found_by,
        decision=decision,
        same_object=same_object or [],
    )
