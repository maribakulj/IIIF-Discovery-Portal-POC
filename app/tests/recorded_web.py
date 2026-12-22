"""Offline stand-in for the external services, answering with recorded responses."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import httpx

RECORDED = Path(__file__).parent / "fixtures" / "recorded"

GALLICA_ARK = "btv1b55002481n"
BODLEIAN_ID = "cb1df5f1-7435-468b-8860-d56db988b929"
EUROPEANA_ID = "/446/LO10352360"
EUROPEANA_ID_WITHOUT_MEDIA = "/320/uuid_56b49544_f045_46ba_9073_d076a793c776"

GALLICA_MANIFEST = f"https://openapi.bnf.fr/iiif/presentation/v3/ark:/12148/{GALLICA_ARK}/manifest.json"
BODLEIAN_MANIFEST = f"https://iiif.bodleian.ox.ac.uk/iiif/manifest/{BODLEIAN_ID}.json"
EUROPEANA_MANIFEST = f"https://iiif.europeana.eu/presentation{EUROPEANA_ID}/manifest"

Reply = Callable[[httpx.Request], httpx.Response]


def recorded(name: str) -> bytes:
    """Return one recorded response."""

    return (RECORDED / name).read_bytes()


class RecordedWeb:
    """Answer the requests of the application the way the real services did.

    ``requests`` keeps what was asked. Anything unknown is a 404, as on the web.
    """

    def __init__(self) -> None:
        self.requests: list[httpx.URL] = []
        self._overrides: dict[str, Reply] = {}

    def reply(
        self,
        prefix: str,
        content: bytes | str = b"",
        *,
        status: int = 200,
        headers: dict[str, str] | None = None,
    ) -> None:
        """Answer every URL starting with ``prefix`` this way."""

        self._overrides[prefix] = lambda _: httpx.Response(status, content=content, headers=headers)

    def fail(self, prefix: str, error: type[httpx.TransportError] = httpx.ConnectError) -> None:
        """Make every URL starting with ``prefix`` unreachable."""

        def raise_error(request: httpx.Request) -> httpx.Response:
            raise error("simulated failure", request=request)

        self._overrides[prefix] = raise_error

    def asked(self, fragment: str) -> list[httpx.URL]:
        """Return the requested URLs containing ``fragment``."""

        return [url for url in self.requests if fragment in str(url)]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        # A pinned connection goes to an address: the name is in the Host header.
        url = request.url.copy_with(host=request.headers["host"].split(":")[0])
        self.requests.append(url)
        for prefix, reply in self._overrides.items():
            if str(url).startswith(prefix):
                return reply(request)
        return self._service(url)

    def _service(self, url: httpx.URL) -> httpx.Response:  # noqa: C901 - one case per service
        query = url.params
        match url.host, url.path:
            case "openapi.bnf.fr", "/recherche/sru/gallica/1.0.0/sru":
                return httpx.Response(200, content=recorded("gallica_search.xml"))
            case "openapi.bnf.fr", "/document/oaidc/gallica/1.0.0/OAIRecord":
                if query["ark"].endswith(GALLICA_ARK):
                    return httpx.Response(200, content=recorded("gallica_notice.xml"))
                return httpx.Response(404, content=recorded("gallica_notice_unknown.json"))
            case "digital.bodleian.ox.ac.uk", "/search/":
                if query["q"] == "zzzqqq":
                    return httpx.Response(200, content=recorded("bodleian_search_empty.json"))
                number = query.get("page", "1")
                if number in ("1", "2", "3"):
                    return httpx.Response(200, content=recorded(f"bodleian_search_page{number}.json"))
                return httpx.Response(400, json={"detail": "Invalid value for page"})
            case "digital.bodleian.ox.ac.uk", path if path == f"/objects/{BODLEIAN_ID}/":
                return httpx.Response(200, content=recorded("bodleian_object.json"))
            case "api.europeana.eu", "/record/v2/search.json":
                name = "europeana_search.json"
                if EUROPEANA_ID_WITHOUT_MEDIA in query["query"]:
                    name = "europeana_record_without_media.json"
                elif "unknown" in query["query"]:
                    return httpx.Response(200, json={"success": True, "totalResults": 0, "items": []})
                return httpx.Response(200, content=recorded(name))
        manifests = {
            GALLICA_MANIFEST: "gallica_manifest_v3.json",
            EUROPEANA_MANIFEST: "europeana_manifest_v2.json",
        }
        if name := manifests.get(str(url)):
            return httpx.Response(200, content=recorded(name))
        return httpx.Response(404)
