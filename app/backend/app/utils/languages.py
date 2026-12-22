"""Normalization of the language labels used by the sources.

Gallica answers with ISO 639-2 codes (``fre``) and French names, Bodleian with
English names, Europeana with a mix of ISO 639-1 and 639-2 codes. The common
schema uses the ISO 639-1 code when there is one, else the ISO 639-2 code.
"""

from __future__ import annotations

from collections.abc import Iterable

_ALIASES: dict[str, tuple[str, ...]] = {
    "ar": ("ara", "arabic", "arabe"),
    "ca": ("cat", "catalan"),
    "cs": ("cze", "ces", "czech", "tchèque"),
    "da": ("dan", "danish", "danois"),
    "de": ("ger", "deu", "german", "allemand"),
    "el": ("gre", "ell", "modern greek", "grec moderne"),
    "en": ("eng", "english", "anglais"),
    "es": ("spa", "spanish", "espagnol"),
    "fa": ("per", "fas", "persian", "persan"),
    "fr": ("fre", "fra", "french", "français"),
    "grc": ("ancient greek", "grec ancien"),
    "he": ("heb", "hebrew", "hébreu"),
    "hu": ("hun", "hungarian", "hongrois"),
    "it": ("ita", "italian", "italien"),
    "ja": ("jpn", "japanese", "japonais"),
    "la": ("lat", "latin"),
    "nl": ("dut", "nld", "dutch", "néerlandais"),
    "oc": ("oci", "occitan"),
    "pl": ("pol", "polish", "polonais"),
    "pt": ("por", "portuguese", "portugais"),
    "ro": ("rum", "ron", "romanian", "roumain"),
    "ru": ("rus", "russian", "russe"),
    "sa": ("san", "sanskrit"),
    "sv": ("swe", "swedish", "suédois"),
    "syr": ("syriac", "syriaque"),
    "tr": ("tur", "turkish", "turc"),
    "zh": ("chi", "zho", "chinese", "chinois"),
}
_CODES = {alias: code for code, aliases in _ALIASES.items() for alias in (code, *aliases)}
_NOT_A_LANGUAGE = {
    "",
    "mul",
    "und",
    "zxx",
    "no linguistic content",
    "sans contenu linguistique",
}


def normalize_languages(values: Iterable[str]) -> list[str]:
    """Return the distinct language codes of ``values``, in order.

    A label that is not in the table is kept in lower case rather than dropped.
    """

    found: dict[str, None] = {}
    for value in values:
        label = value.strip().lower()
        if label not in _NOT_A_LANGUAGE:
            found[_CODES.get(label, label)] = None
    return list(found)
