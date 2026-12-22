"""Record what is really exchanged with the sources, on request.

Nothing is recorded by default. Inside :func:`record_exchanges`, every request
made to a source is kept with its raw answer, including the requests made from
the tasks and threads started there, which inherit the context.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC, datetime

from app.config.settings import settings
from app.utils.error_sanitizer import sanitize_error_message


@dataclass(frozen=True)
class Exchange:
    """One request to a source and its answer, without the API key."""

    url: str
    received_at: str
    status_code: int | None
    body: bytes
    error: str | None = None


_recorder: ContextVar[list[Exchange] | None] = ContextVar("exchange_recorder", default=None)


@contextmanager
def record_exchanges() -> Iterator[list[Exchange]]:
    """Collect the exchanges made inside the block."""

    exchanges: list[Exchange] = []
    token = _recorder.set(exchanges)
    try:
        yield exchanges
    finally:
        _recorder.reset(token)


def is_recording() -> bool:
    """Tell whether answers must come from the sources rather than from a cache."""

    return _recorder.get() is not None


def log_exchange(
    url: str, *, status_code: int | None = None, body: bytes = b"", error: str | None = None
) -> None:
    """Keep an exchange when a recorder is active.

    Europeana copies the caller's key into the links it returns: it is removed
    from the body as well as from the URL.
    """

    exchanges = _recorder.get()
    if exchanges is None:
        return
    secret = settings.europeana_api_key.encode()
    exchanges.append(
        Exchange(
            url=sanitize_error_message(url),
            received_at=utc_now(),
            status_code=status_code,
            body=body.replace(secret, b"***") if secret else body,
            error=sanitize_error_message(error) if error else None,
        )
    )


def utc_now() -> str:
    """Return the current time, in UTC, as an ISO 8601 string."""

    return datetime.now(UTC).isoformat(timespec="seconds")
