"""Manifests published by the libraries whose objects an aggregator describes."""

from __future__ import annotations

import re

#: Address of a whole Gallica document. The page of one view (``/f12``) is not one.
_GALLICA_RE = re.compile(r"https?://gallica\.bnf\.fr/ark:/12148/([a-z0-9]+)")
#: Persistent address of a volume digitised by the Bayerische Staatsbibliothek.
_BSB_RE = re.compile(r"https?://mdz-nbn-resolving\.de/urn:nbn:de:bvb:12-(bsb\d{8})-\d")


def gallica_manifest_url(ark: str) -> str:
    """Public address of a Gallica manifest, open to the browser of any reader (CORS)."""

    return f"https://openapi.bnf.fr/iiif/presentation/v3/ark:/12148/{ark}/manifest.json"


def holder_manifest_url(page_url: str | None) -> str | None:
    """Return the manifest of the object that a page of its library designates.

    None for any address that does not designate exactly one whole object.
    """

    if match := _GALLICA_RE.fullmatch(page_url or ""):
        return gallica_manifest_url(match[1])
    if match := _BSB_RE.fullmatch(page_url or ""):
        return f"https://api.digitale-sammlungen.de/iiif/presentation/v2/{match[1]}/manifest"
    return None
