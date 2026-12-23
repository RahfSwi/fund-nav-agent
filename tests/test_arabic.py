import pytest

from src.services.terms_reader.arabic import contains, find_phrase, normalize_digits, skeleton


@pytest.mark.parametrize("distorted, clean", [
    ("الصررندوق", "الصندوق"),            # a reh after the wide letter ص
    ("رسااااااااوم", "رسوم"),             # alefs inside the word
    ("سررنوي", "سنوي"),
    ("يتقاضررى", "يتقاضى"),
    ("بشرركل", "بشكل"),
    ("الإدارة", "الاداره"),               # folding: hamza, teh marbuta
    ("الإضاأي", "الإضافي"),               # the table font returns feh as an alef-like letter
])
def test_distorted_word_meets_clean_word(distorted, clean):
    assert skeleton(distorted) == skeleton(clean)


def test_arabic_digits_become_ascii():
    assert normalize_digits("٣٦,٠٠٠ و ۱٫۷۵") == "36,000 و 1٫75"


def test_find_phrase_returns_span_in_the_original_text():
    text = "ثم رسررروم الاداره تدفع"
    (start, end), = find_phrase(text, "رسوم الإدارة")
    assert text[start:end].startswith("رسررروم") and text[start:end].endswith("الاداره")


def test_management_fee_label_does_not_match_property_management_fee():
    text = "رسوم الإدارة العقارية 3% 5%"
    assert find_phrase(text, "رسوم الإدارة", not_followed_by=("العقار",)) == []
    assert find_phrase(text, "رسوم الإدارة") != []          # without the guard it would have matched


def test_contains_is_whole_phrase():
    assert contains("يتم الدفع بشرركل ربع سررنوي حسب العقد", "ربع سنوي")
    assert not contains("يتم الدفع بشكل نصف سنوي", "ربع سنوي")
