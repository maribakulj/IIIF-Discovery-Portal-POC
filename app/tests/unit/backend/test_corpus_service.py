"""Research corpora, over recorded responses of the three sources."""

import asyncio
import csv
import hashlib
import json
import sqlite3
from pathlib import Path

import pytest
from app.api.dependencies import get_corpus_service, get_registry
from app.config.settings import settings
from app.services.corpus_service import CorpusService
from app.utils.errors import BadRequestError, NotFoundError
from recorded_web import BODLEIAN_ID, RecordedWeb, recorded

DANTE = f"bodleian:{BODLEIAN_ID}"
SRU = "https://openapi.bnf.fr/recherche/sru"
BODLEIAN = "https://digital.bodleian.ox.ac.uk/search/"

pytestmark = pytest.mark.usefixtures("europeana_key")


@pytest.fixture()
def corpora(tmp_path: Path) -> CorpusService:
    """A service with one empty corpus."""

    service = CorpusService(get_registry(), tmp_path / "data" / "corpora.sqlite")
    asyncio.run(service.create("Dante", "Où sont les manuscrits de Dante ?"))
    return service


def _search(corpora: CorpusService, **kwargs):
    options = {"query": "dante", "page_size": 6, **kwargs}
    return asyncio.run(corpora.search("Dante", options.pop("query"), **options))


def _outcomes(search) -> dict:
    return {outcome.source: outcome for outcome in search.outcomes}


def _rows(corpora: CorpusService, sql: str) -> list:
    with sqlite3.connect(corpora._store.path) as db:
        return db.execute(sql).fetchall()


def test_search_keeps_the_outcome_of_every_source(corpora: CorpusService) -> None:
    result = _search(corpora)

    assert len(result.items) == result.new_items == 18
    outcomes = _outcomes(result.search)
    assert {name: (o.status, o.total, o.received) for name, o in outcomes.items()} == {
        "bodleian": ("ok", 44, 6),
        "europeana": ("ok", 12648, 6),
        "gallica": ("ok", 567, 6),
    }
    assert not any(outcome.complete for outcome in outcomes.values())


def test_silence_failure_and_omission_are_told_apart(
    corpora: CorpusService, web: RecordedWeb
) -> None:
    web.reply(SRU, status=503)
    result = _search(corpora, query="zzzqqq", sources=["gallica", "bodleian"])

    outcomes = _outcomes(result.search)
    assert (outcomes["bodleian"].status, outcomes["bodleian"].total) == ("ok", 0)
    assert outcomes["bodleian"].complete is True
    assert (outcomes["gallica"].status, outcomes["gallica"].total) == ("error", None)
    assert outcomes["gallica"].complete is False
    assert outcomes["europeana"].status == "not_queried"


def test_raw_answers_are_kept_without_the_api_key(
    corpora: CorpusService, europeana_key: str
) -> None:
    _search(corpora)
    rows = _rows(corpora, "SELECT source, url, status_code, sha256, body FROM exchange")

    assert {row[0] for row in rows} == {"bodleian", "europeana", "gallica"}
    for source, url, status, digest, body in rows:
        assert status == 200
        assert digest == hashlib.sha256(body).hexdigest()
        if source == "gallica":
            # The answer of the service, before any adaptation of ours.
            assert body == recorded("gallica_search.xml")
        if source == "europeana":
            assert "wskey=" in url
            assert json.loads(body)["totalResults"] == 12648
    assert europeana_key.encode() not in corpora._store.path.read_bytes()


def test_failed_requests_are_part_of_the_trace(corpora: CorpusService, web: RecordedWeb) -> None:
    web.reply(SRU, status=503)
    web.fail(BODLEIAN)
    _search(corpora, sources=["gallica", "bodleian"])
    rows = _rows(corpora, "SELECT source, status_code, error FROM exchange ORDER BY source")
    assert [(source, status, bool(error)) for source, status, error in rows] == [
        ("bodleian", None, True),
        ("gallica", 503, True),
    ]


def test_corpus_search_does_not_reuse_the_search_cache(
    corpora: CorpusService, web: RecordedWeb
) -> None:
    async def run() -> None:
        await get_registry().get("gallica").search("dante", {}, 1, 6)
        await corpora.search("Dante", "dante", sources=["gallica"], page_size=6)

    asyncio.run(run())
    assert len(web.asked("/sru")) == 2


def test_corpus_search_waits_for_the_quota(corpora: CorpusService) -> None:
    """The federated search refuses at once; a corpus must not record that failure."""

    gallica = get_registry().get("gallica")
    gallica._search_interval = settings.request_timeout_seconds
    for query in ("one", "two"):
        result = _search(corpora, query=query, sources=["gallica"])
        assert _outcomes(result.search)["gallica"].status == "ok"


def test_latest_decision_applies_and_the_earlier_ones_are_kept(corpora: CorpusService) -> None:
    _search(corpora)
    asyncio.run(corpora.decide("Dante", [DANTE], "excluded", "copie tardive"))
    response = asyncio.run(corpora.decide("Dante", [DANTE, DANTE], "retained", "daté du XIVe s."))

    assert response.recorded == 1
    summary = response.summary
    assert (summary.items, summary.retained, summary.excluded, summary.undecided) == (18, 1, 0, 17)
    view = asyncio.run(corpora.show("Dante", decision="retained"))
    assert [item.id for item in view.items] == [DANTE]
    assert view.items[0].decision is not None
    assert view.items[0].decision.reason == "daté du XIVe s."
    assert _rows(corpora, "SELECT count(*) FROM decision") == [(2,)]


def test_records_of_one_object_are_kept_and_linked(
    corpora: CorpusService, web: RecordedWeb
) -> None:
    """Two records of one volume: neither may vanish, and a decision is about one."""

    web.reply("https://api.europeana.eu/", recorded("europeana_search_creator_uris.json"))
    result = _search(corpora, sources=["europeana"], page_size=4)
    assert len(result.items) == 4

    first, second, *_ = asyncio.run(corpora.show("Dante")).items
    assert (first.same_object, second.same_object) == ([second.id], [first.id])
    asyncio.run(corpora.decide("Dante", [first.id], "retained", "édition de 1874"))
    summary = asyncio.run(corpora.show("Dante")).summary
    assert (summary.retained, summary.undecided) == (1, 3)


def test_decision_about_an_item_never_found_records_nothing(corpora: CorpusService) -> None:
    _search(corpora)
    with pytest.raises(BadRequestError, match="gallica:ark:/12148/x"):
        asyncio.run(
            corpora.decide("Dante", [DANTE, "gallica:ark:/12148/x"], "retained", "pertinent")
        )
    assert asyncio.run(corpora.show("Dante")).summary.retained == 0


def test_decision_needs_a_reason(corpora: CorpusService) -> None:
    _search(corpora)
    with pytest.raises(BadRequestError, match="reason"):
        asyncio.run(corpora.decide("Dante", [DANTE], "excluded", "  "))


def test_replay_shows_what_changed(corpora: CorpusService, web: RecordedWeb) -> None:
    _search(corpora, sources=["bodleian"], page_size=50)
    first = json.loads(recorded("bodleian_search_page1.json"))
    gone = first["member"].pop(1)
    first["member"][0]["displayFields"]["title"] = ["Commedia"]
    first["totalItems"] = 43
    # Page 1 has no "page" parameter; pages 2 and 3 keep their recorded answer.
    for number in (2, 3):
        web.reply(f"{BODLEIAN}?q=dante&page={number}", recorded(f"bodleian_search_page{number}.json"))
    web.reply(BODLEIAN, json.dumps(first))

    comparison = asyncio.run(corpora.replay("Dante", 1))

    assert comparison.after.replay_of == comparison.before.id == 1
    (bodleian,) = comparison.sources
    assert (bodleian.total_before, bodleian.total_after) == (44, 43)
    assert bodleian.conclusive is True
    assert [item.id.split(":")[1] in str(gone["id"]) for item in bodleian.absent] == [True]
    assert [(c.id, c.fields["title"]) for c in bodleian.changed] == [
        (DANTE, ("Divine Comedy.", "Commedia"))
    ]
    assert bodleian.appeared == []


def test_replay_of_an_unchanged_partial_search(corpora: CorpusService) -> None:
    _search(corpora)
    comparison = asyncio.run(corpora.replay("Dante", 1))
    for source in comparison.sources:
        assert source.comparable
        assert not source.conclusive
        assert (source.appeared, source.absent, source.changed) == ([], [], [])


def test_outage_during_a_replay_is_not_a_disappearance(
    corpora: CorpusService, web: RecordedWeb
) -> None:
    _search(corpora, sources=["gallica"])
    web.reply(SRU, status=503)
    (gallica,) = asyncio.run(corpora.replay("Dante", 1)).sources
    assert gallica.comparable is False
    assert "503" in (gallica.reason or "")
    assert gallica.absent == []


def test_csv_export(corpora: CorpusService) -> None:
    _search(corpora)
    asyncio.run(corpora.decide("Dante", [DANTE], "retained", "=1+1"))
    export = asyncio.run(corpora.export("Dante", "csv"))

    path = Path(export.path)
    assert path.parent == corpora._store.path.parent
    with path.open(encoding="utf-8-sig", newline="") as file:
        rows = {row["id"]: row for row in csv.DictReader(file)}
    assert len(rows) == 18
    assert rows[DANTE]["decision"] == "retained"
    assert rows[DANTE]["reason"] == "'=1+1", "a spreadsheet would run it"
    assert rows[DANTE]["found_by"] == "1"


def test_json_export_holds_the_whole_trace(corpora: CorpusService, europeana_key: str) -> None:
    _search(corpora)
    asyncio.run(corpora.decide("Dante", [DANTE], "retained", "XIVe siècle"))
    text = Path(asyncio.run(corpora.export("Dante", "json")).path).read_text(encoding="utf-8")
    document = json.loads(text)

    assert document["corpus"]["question"] == "Où sont les manuscrits de Dante ?"
    assert len(document["items"]) == 18
    assert len(document["exchanges"]) == 3
    assert document["decisions"][0]["item_id"] == DANTE
    assert europeana_key not in text


def test_name_of_a_corpus_cannot_choose_the_folder(corpora: CorpusService) -> None:
    asyncio.run(corpora.create("../../etc/x", "?"))
    path = Path(asyncio.run(corpora.export("../../etc/x", "json")).path)
    assert path.parent == corpora._store.path.parent


@pytest.mark.parametrize(
    "options",
    [
        {"page_size": 51},
        {"page": 0},
        {"sources": []},
        {"sources": ["nowhere"]},
        {"sources": ["manifest_by_url"]},
        {"query": " "},
    ],
)
def test_invalid_search_is_refused_and_not_recorded(corpora: CorpusService, options: dict) -> None:
    with pytest.raises(BadRequestError):
        _search(corpora, **options)
    assert asyncio.run(corpora.show("Dante")).searches == []


def test_unknown_corpus_or_search(corpora: CorpusService, web: RecordedWeb) -> None:
    with pytest.raises(NotFoundError):
        asyncio.run(corpora.search("Pétrarque", "laura"))
    with pytest.raises(NotFoundError):
        asyncio.run(corpora.replay("Dante", 99))
    with pytest.raises(BadRequestError, match="already exists"):
        asyncio.run(corpora.create("Dante", "?"))
    assert web.requests == []


def test_another_database_is_left_untouched(tmp_path: Path) -> None:
    path = tmp_path / "other.sqlite"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE notes (text)")
    with pytest.raises(BadRequestError, match="not a corpus database"):
        asyncio.run(CorpusService(get_registry(), path).create("x", "?"))
    with sqlite3.connect(path) as db:
        assert db.execute("SELECT name FROM sqlite_master").fetchall() == [("notes",)]


def test_corpora_are_disabled_by_default(tmp_path: Path) -> None:
    pytest.importorskip("mcp")
    from app.mcp.server import build_server

    def tool_names() -> set[str]:
        return {tool.name for tool in asyncio.run(build_server().list_tools())}

    settings.corpus_path = ""
    assert get_corpus_service() is None
    assert not any(name.startswith("corpus_") for name in tool_names())

    settings.corpus_path = str(tmp_path / "corpora.sqlite")
    assert {name for name in tool_names() if name.startswith("corpus_")} == {
        "corpus_create",
        "corpus_decide",
        "corpus_export",
        "corpus_list",
        "corpus_replay",
        "corpus_search",
        "corpus_show",
    }


def test_corpus_tools_through_mcp(corpora: CorpusService) -> None:
    pytest.importorskip("mcp")
    from app.mcp.server import build_server

    server = build_server(corpora=corpora)

    async def run():
        _, found = await server.call_tool(
            "corpus_search", {"corpus": "Dante", "query": "dante", "page_size": 6}
        )
        await server.call_tool(
            "corpus_decide",
            {"corpus": "Dante", "item_ids": [DANTE], "status": "retained", "reason": "XIVe s."},
        )
        _, view = await server.call_tool("corpus_show", {"corpus": "Dante", "decision": "retained"})
        with pytest.raises(Exception, match="not_found"):
            await server.call_tool("corpus_show", {"corpus": "Pétrarque"})
        return found, view

    found, view = asyncio.run(run())
    assert found["new_items"] == 18
    assert view["matching_items"] == 1
