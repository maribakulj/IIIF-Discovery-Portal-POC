"""Tests for the normalization of language labels."""

from app.utils.languages import normalize_languages


def test_labels_of_every_source_converge() -> None:
    assert normalize_languages(["fre", "français"]) == ["fr"]
    assert normalize_languages(["Italian"]) == ["it"]
    assert normalize_languages(["ita", "it"]) == ["it"]


def test_absence_of_language_is_not_a_language() -> None:
    assert normalize_languages(["Sans contenu linguistique", "No linguistic content", "mul"]) == []


def test_unknown_label_is_kept() -> None:
    assert normalize_languages(["Greek"]) == ["greek"]
