"""MCP server exposing Clafoutis tools, resources and prompts.

Supported transports
--------------------

The server can run over three MCP transports:

- ``stdio``   — standard desktop-client transport (Claude Desktop, etc.)
- ``sse``     — Server-Sent Events over HTTP (browser / HTTP clients)
- ``streamable-http`` — bidirectional HTTP streaming, the recommended
  transport for web-hosted deployments such as Hugging Face Spaces

Console scripts::

    clafoutis-mcp              # stdio (default)
    clafoutis-mcp-http         # streamable HTTP (127.0.0.1:8765 by default)

All three transports are served by the same :class:`FastMCP` instance
built by :func:`build_server`, which delegates to
:class:`app.mcp.tools.MCPTools`. No business logic lives in this module
— it only wires MCP concepts (tools / resources / prompts) to the same
services as the REST layer (specs §13).
"""

import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    # Only imported for type-checking; build_server() still raises a nice
    # RuntimeError at runtime when the optional mcp package is missing.
    from mcp.server.fastmcp import Context
else:
    # Resolved at runtime so FastMCP can introspect the annotation and
    # recognize the Context dependency. The module import is wrapped so
    # callers without the [mcp] extra still get our helpful build_server
    # error rather than a bare ImportError when importing this module.
    try:
        from mcp.server.fastmcp import Context
    except ImportError:  # pragma: no cover - unit-tested via build_server guard
        Context = None  # type: ignore[assignment,misc]

from app.api.dependencies import get_corpus_service, get_manifest_verifier, get_registry
from app.config.settings import settings
from app.connectors.registry import ConnectorRegistry
from app.mcp.tools import MCPTools
from app.models.corpus_models import (
    CorpusComparison,
    CorpusDecisionsResponse,
    CorpusesResponse,
    CorpusExport,
    CorpusSearchResult,
    CorpusSummary,
    CorpusView,
    DecisionFilter,
    DecisionStatus,
    ExportFormat,
)
from app.models.import_models import ImportResponse
from app.models.manifest_models import (
    OpenInMiradorResponse,
    ResolveManifestResponse,
)
from app.models.normalized_item import NormalizedItem
from app.models.search_models import (
    SearchFilters,
    SearchResponse,
)
from app.models.source_models import SourcesResponse
from app.services.corpus_service import CorpusService
from app.utils.error_sanitizer import sanitize_error_message
from app.utils.errors import AppError, BadRequestError, NotFoundError, UpstreamError
from app.utils.http_client import reset_shared_client

logger = logging.getLogger(__name__)


SERVER_INSTRUCTIONS = """\
Clafoutis federates search over cultural-heritage institutions (Gallica,
Bodleian, Europeana, generic IIIF manifest-by-URL) and exposes normalized
results that embed IIIF manifest URLs ready to open in Mirador.

Pick the right tool:
- search_items: free-text query across sources. Use filters.has_iiif_manifest=true
  when you only want items announced with a manifest. partial_failures names the
  sources that did not answer: say so instead of concluding that nothing exists.
- list_sources: discover which sources are registered and healthy.
- get_item: fetch a single normalized item by "source:source_item_id".
- resolve_manifest: download and check the manifest of a known item. "resolved"
  means it was read, "unverified" that its server could not be asked.
- open_in_mirador: get reader_url, a link that opens up to 16 manifests side by
  side in the web reader. Give that link to the user.
- import_url: find and check the manifest behind a free-form URL.

Manifest URLs in search results are announced by the source, not checked. Call
resolve_manifest before asserting that an item can be read.

Prefer the `clafoutis://sources` resource for catalogue browsing and the
`clafoutis://item/{global_id}` template for one-off reads.
"""


CORPUS_INSTRUCTIONS = """
Research corpora (corpus_* tools) keep a justified and replayable selection:
- corpus_create: name a corpus and state its research question.
- corpus_search: like search_items, but the search, the raw answer and the outcome
  of every source are kept. An outcome "error" or "not_queried" never means that
  the source holds nothing, and "complete": false means that results remain.
- corpus_show: progress, past searches, and items by decision.
- corpus_decide: retain or exclude items. The researcher decides, not you: propose
  a decision and its reason, and call this tool only once they have agreed.
- corpus_replay: run a past search again and see what changed.
- corpus_export: write the corpus to a CSV or JSON file.
"""


def _mcp_error_from(exc: Exception) -> Exception:
    """Convert a domain exception into an MCP-friendly error.

    FastMCP serializes the string representation of raised exceptions to the
    client. Sanitize the message to prevent secret leakage and prepend a
    stable error tag so LLM clients can branch on it.
    """

    if isinstance(exc, BadRequestError):
        tag = "bad_request"
    elif isinstance(exc, NotFoundError):
        tag = "not_found"
    elif isinstance(exc, UpstreamError):
        tag = "source_unavailable"
    elif isinstance(exc, AppError):
        tag = "application_error"
    else:
        return exc
    return type(exc)(f"{tag}: {sanitize_error_message(exc)}")


@asynccontextmanager
async def _lifespan(_server: Any) -> AsyncIterator[dict[str, Any]]:
    """Startup / shutdown hooks for the MCP server.

    On shutdown, close the shared httpx AsyncClient so the HTTP transport
    does not leak its connection pool when the process is terminated.
    """

    try:
        yield {}
    finally:
        await reset_shared_client()


def _register_tools(server: Any, tools: MCPTools) -> None:  # noqa: C901 - tool wiring is linear
    """Register every MCP tool on the FastMCP server."""

    from mcp.types import ToolAnnotations

    read_only = ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, openWorldHint=True
    )
    idempotent = ToolAnnotations(
        readOnlyHint=False,
        destructiveHint=False,
        idempotentHint=True,
        openWorldHint=True,
    )

    @server.tool(annotations=read_only)
    async def search_items(
        query: str,
        ctx: Context,
        sources: list[str] | None = None,
        filters: SearchFilters | None = None,
        page: int = 1,
        page_size: int = 24,
    ) -> SearchResponse:
        """Search patrimonial items across registered sources.

        Emits MCP progress events and info-level log messages so long-running
        searches feel responsive in compatible clients.
        """

        await ctx.info(f"Federating search query={query!r} page={page}")
        await ctx.report_progress(progress=0, total=2, message="dispatching sources")
        try:
            response = await tools.search_items(
                query=query,
                sources=sources,
                filters=filters.model_dump(exclude_none=True) if filters else None,
                page=page,
                page_size=page_size,
            )
        except AppError as exc:
            raise _mcp_error_from(exc) from exc

        await ctx.report_progress(
            progress=2,
            total=2,
            message=f"{len(response.results)} results from {len(response.sources_used)} sources",
        )
        if response.partial_failures:
            await ctx.warning(
                f"{len(response.partial_failures)} source(s) degraded/failed"
            )
        return response

    @server.tool(annotations=read_only)
    async def get_item(global_id: str) -> NormalizedItem:
        """Return a normalized item by its 'source:source_item_id' identifier."""

        try:
            return await tools.get_item(global_id)
        except AppError as exc:
            raise _mcp_error_from(exc) from exc

    @server.tool(annotations=read_only)
    async def resolve_manifest(
        source: str,
        source_item_id: str,
        record_url: str | None = None,
    ) -> ResolveManifestResponse:
        """Find the IIIF manifest of a known item and check that it can be read."""

        try:
            return await tools.resolve_manifest(
                source=source, source_item_id=source_item_id, record_url=record_url
            )
        except AppError as exc:
            raise _mcp_error_from(exc) from exc

    @server.tool(annotations=idempotent)
    async def open_in_mirador(
        manifest_urls: list[str], workspace: str = "default"
    ) -> OpenInMiradorResponse:
        """Return a link (reader_url) opening these manifests in the web reader.

        Every URL is validated against SSRF rules (HTTPS/HTTP only, no private
        or loopback hosts, no credentials). Duplicate URLs collapse to one.
        """

        try:
            return await tools.open_in_mirador(
                manifest_urls=manifest_urls, workspace=workspace
            )
        except AppError as exc:
            raise _mcp_error_from(exc) from exc

    @server.tool(annotations=read_only)
    async def list_sources() -> SourcesResponse:
        """List registered sources with capabilities and health flags."""

        return await tools.list_sources()

    @server.tool(annotations=read_only)
    async def import_url(url: str) -> ImportResponse:
        """Find the source, item and checked manifest behind a free-form URL."""

        try:
            return await tools.import_url(url)
        except AppError as exc:
            raise _mcp_error_from(exc) from exc


def _register_corpus_tools(server: Any, corpora: CorpusService) -> None:  # noqa: C901 - linear
    """Register the corpus tools, which write to a local database."""

    from mcp.types import ToolAnnotations

    read_only = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)
    additive = ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False
    )
    searching = ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True
    )

    @server.tool(annotations=additive)
    async def corpus_create(name: str, question: str) -> CorpusSummary:
        """Create a corpus that answers a research question."""

        try:
            return await corpora.create(name, question)
        except AppError as exc:
            raise _mcp_error_from(exc) from exc

    @server.tool(annotations=read_only)
    async def corpus_list() -> CorpusesResponse:
        """List the corpora and their progress."""

        try:
            return await corpora.list_all()
        except AppError as exc:
            raise _mcp_error_from(exc) from exc

    @server.tool(annotations=searching)
    async def corpus_search(
        corpus: str,
        query: str,
        sources: list[str] | None = None,
        page: int = 1,
        page_size: int = 24,
    ) -> CorpusSearchResult:
        """Search the sources and add the search and its results to a corpus.

        Every searchable source is asked unless ``sources`` is given. Up to 50
        results per source and per page; ask for the next page to go further.
        """

        try:
            return await corpora.search(
                corpus, query, sources=sources, page=page, page_size=page_size
            )
        except AppError as exc:
            raise _mcp_error_from(exc) from exc

    @server.tool(annotations=read_only)
    async def corpus_show(
        corpus: str, decision: DecisionFilter | None = None, limit: int = 50, offset: int = 0
    ) -> CorpusView:
        """Show the progress, the searches and the items of a corpus."""

        try:
            return await corpora.show(corpus, decision=decision, limit=limit, offset=offset)
        except AppError as exc:
            raise _mcp_error_from(exc) from exc

    @server.tool(annotations=additive)
    async def corpus_decide(
        corpus: str, item_ids: list[str], status: DecisionStatus, reason: str
    ) -> CorpusDecisionsResponse:
        """Record the researcher's decision about items, with its reason.

        Call it only after the researcher has agreed. An earlier decision is kept
        in the journal; the latest one applies.
        """

        try:
            return await corpora.decide(corpus, item_ids, status, reason)
        except AppError as exc:
            raise _mcp_error_from(exc) from exc

    @server.tool(annotations=searching)
    async def corpus_replay(corpus: str, search_id: int) -> CorpusComparison:
        """Run a past search again and compare: items appeared, absent, changed.

        An absence means that the source no longer returns the item only when
        ``conclusive`` is true.
        """

        try:
            return await corpora.replay(corpus, search_id)
        except AppError as exc:
            raise _mcp_error_from(exc) from exc

    @server.tool(annotations=additive)
    async def corpus_export(corpus: str, file_format: ExportFormat = "csv") -> CorpusExport:
        """Write a corpus to a new file next to its database, and return the path.

        ``csv``: items and decisions. ``json``: also searches, requests and journal.
        """

        try:
            return await corpora.export(corpus, file_format)
        except AppError as exc:
            raise _mcp_error_from(exc) from exc


def _register_resources(server: Any, tools: MCPTools) -> None:
    """Register MCP Resources and Resource Templates on the FastMCP server."""

    @server.resource(
        "clafoutis://sources",
        name="sources",
        title="Registered cultural-heritage sources",
        description=(
            "Read-only snapshot of every registered source with its capabilities "
            "and health status. Useful for clients to discover what to filter on."
        ),
        mime_type="application/json",
    )
    async def sources_resource() -> dict[str, Any]:
        response = await tools.list_sources()
        dumped: dict[str, Any] = response.model_dump()
        return dumped

    @server.resource(
        "clafoutis://item/{global_id}",
        name="item",
        title="Normalized item by global id",
        description=(
            "Fetch a single NormalizedItem by its ``source:source_item_id`` "
            "identifier. Same payload as the REST /api/item/{id} endpoint."
        ),
        mime_type="application/json",
    )
    async def item_resource(global_id: str) -> dict[str, Any]:
        try:
            item = await tools.get_item(global_id)
        except AppError as exc:
            raise _mcp_error_from(exc) from exc
        dumped: dict[str, Any] = item.model_dump()
        return dumped

    @server.resource(
        "clafoutis://schema/normalized_item",
        name="normalized_item_schema",
        title="JSON schema of the normalized item payload",
        description=(
            "Canonical JSON Schema for NormalizedItem. Use this to auto-generate "
            "client-side typings or to verify the shape of tool outputs."
        ),
        mime_type="application/schema+json",
    )
    async def normalized_item_schema_resource() -> str:
        return json.dumps(NormalizedItem.model_json_schema(), ensure_ascii=False)


def _register_prompts(server: Any) -> None:
    """Register reusable MCP prompts on the FastMCP server."""

    @server.prompt(
        name="find_heritage_items",
        title="Find heritage items across federated sources",
        description=(
            "Starter prompt that asks the model to search Clafoutis for a topic "
            "and summarize the results. Parameterized so clients can reuse it."
        ),
    )
    def find_heritage_items(
        topic: str,
        sources: str | None = None,
        iiif_only: bool = False,
    ) -> str:
        """Prompt template: search for heritage items about ``topic``."""

        filter_hint = " Use filters={has_iiif_manifest: true}." if iiif_only else ""
        sources_hint = (
            f" Restrict to sources={sources.split(',')}." if sources else ""
        )
        return (
            f"You are helping a researcher explore cultural-heritage collections.\n"
            f"Call the `search_items` tool with query=\"{topic}\"."
            f"{sources_hint}{filter_hint}\n"
            "Then summarize the 5 most relevant results: for each, give title, "
            "institution, date, and whether a IIIF manifest is available. "
            "Suggest follow-up searches if results are sparse."
        )

    @server.prompt(
        name="compare_items",
        title="Compare two normalized items side by side",
        description=(
            "Prompt template for side-by-side comparison of two Clafoutis items. "
            "The model resolves both manifests and opens them together in Mirador."
        ),
    )
    def compare_items(global_id_a: str, global_id_b: str) -> str:
        return (
            f"Fetch items {global_id_a} and {global_id_b} using `get_item`. "
            f"Then call `open_in_mirador` with both manifest URLs. "
            "Finally, produce a concise comparison covering: title, date, "
            "institution, creators, IIIF availability and any rights information."
        )

    @server.prompt(
        name="explore_source",
        title="Explore a single source catalogue",
        description=(
            "Guide the model to introspect a single source: capabilities, "
            "sample results, manifest coverage."
        ),
    )
    def explore_source(source: str, sample_query: str = "book") -> str:
        return (
            f"Read `clafoutis://sources` and summarize what source '{source}' "
            "advertises (search, get_item, resolve_manifest, healthy). Then call "
            f"`search_items(query=\"{sample_query}\", sources=[\"{source}\"], "
            "page_size=5)` and describe the first few hits. Highlight items "
            "that carry a IIIF manifest."
        )


_LOCAL_HOSTS = ("127.0.0.1", "localhost", "::1")


def _split(value: str) -> list[str]:
    return [entry.strip() for entry in value.split(",") if entry.strip()]


def _transport_security() -> Any:
    """Accept local clients and the hosts and origins named in the settings."""

    from mcp.server.transport_security import TransportSecuritySettings

    local = ["127.0.0.1", "localhost", "[::1]"]
    named = _split(settings.mcp_allowed_hosts)
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        # Clients leave out the default port, hence both forms.
        allowed_hosts=[entry for host in [*local, *named] for entry in (host, f"{host}:*")],
        allowed_origins=[
            *(f"http://{host}:*" for host in local),
            *(f"https://{host}" for host in named),
            *_split(settings.mcp_allowed_origins),
        ],
    )


def build_server(
    registry: ConnectorRegistry | None = None, corpora: CorpusService | None = None
):
    """Build a FastMCP server wired to Clafoutis tools, resources and prompts.

    ``mcp`` is imported lazily so the default backend install stays slim
    and REST tests run without the optional extra.
    """

    try:
        from mcp.server.fastmcp import FastMCP
    except ImportError as err:  # pragma: no cover - import guarded at runtime
        raise RuntimeError(
            "The 'mcp' extra is required to run the MCP server. "
            "Install with: pip install -e '.[mcp]'"
        ) from err

    tools = MCPTools(registry or get_registry(), get_manifest_verifier())
    corpora = corpora or get_corpus_service()
    # Host, port and accepted Host headers go together: FastMCP derives its
    # DNS-rebinding protection from the host given here, not from a later change.
    server = FastMCP(
        "clafoutis",
        instructions=SERVER_INSTRUCTIONS + (CORPUS_INSTRUCTIONS if corpora else ""),
        lifespan=_lifespan,
        host=settings.mcp_host,
        port=settings.mcp_port,
        transport_security=_transport_security(),
    )
    _register_tools(server, tools)
    if corpora:
        _register_corpus_tools(server, corpora)
    _register_resources(server, tools)
    _register_prompts(server)
    return server


# --- Transports / console entry points ---------------------------------------


def run_stdio() -> None:
    """Console script entry point: run the server over stdio."""

    build_server().run("stdio")


def run_http() -> None:
    """Console script entry point: run the server over streamable HTTP.

    ``CLAFOUTIS_MCP_HOST`` and ``CLAFOUTIS_MCP_PORT`` choose where to listen
    (``127.0.0.1:8765`` by default). Behind a public name, list it in
    ``CLAFOUTIS_MCP_ALLOWED_HOSTS``: requests for any other host are refused.
    """

    if settings.mcp_host not in _LOCAL_HOSTS and not _split(settings.mcp_allowed_hosts):
        logger.warning(
            "Listening on %s but answering local clients only: set "
            "CLAFOUTIS_MCP_ALLOWED_HOSTS to the public host name(s) of this server.",
            settings.mcp_host,
        )
    if settings.mcp_host not in _LOCAL_HOSTS and settings.corpus_path.strip():
        logger.warning("The corpora are writable by anyone who can reach this server.")
    build_server().run("streamable-http")


if __name__ == "__main__":  # pragma: no cover
    run_stdio()
