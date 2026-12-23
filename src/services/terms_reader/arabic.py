"""Reading Arabic text that a PDF extractor has distorted.

The Terms and Conditions PDF draws some Arabic words with stretched letters. The extractor then returns the
word with a letter repeated (الصندوق comes back as الصررندوق) or with extra alefs inside it (رسوم comes back as
رسااااااوم). The numbers around the words are fine. So labels are matched on a "skeleton": folded letters,
no alef, no feh, no repeated letter, and no reh straight after ص ض س ش (where the stretch shows up as a reh).
In the table font the extractor also returns feh as an alef-like letter (صافي comes back as صاأي), so feh is left
out along with alef. The same function is applied to the text and to the label, so they meet.
"""
import re
import unicodedata
from functools import lru_cache

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")
_FOLD = {"أ": "ا", "إ": "ا", "آ": "ا", "ٱ": "ا", "ى": "ي", "ة": "ه", "ؤ": "و", "ئ": "ي"}
_TATWEEL = "ـ"
_STRETCHED = "صضسش"        # letters the PDF draws wide; the extractor puts a reh after them


def normalize_digits(text: str) -> str:
    return text.translate(_DIGITS)


@lru_cache(maxsize=1024)       # the same page is searched for many labels
def skeleton_with_map(text: str) -> tuple[str, tuple[int, ...]]:
    """The skeleton of `text` and, for each skeleton letter, its index in `text`."""
    letters: list[str] = []
    index: list[int] = []
    for i, raw in enumerate(text):
        for ch in unicodedata.normalize("NFKC", raw):
            ch = _FOLD.get(ch, ch)
            if ch == _TATWEEL or not ("ء" <= ch <= "ي"):
                continue                      # spaces, digits, punctuation, diacritics
            if ch in ("ا", "ف"):
                continue
            if ch == "ر" and letters and letters[-1] in _STRETCHED:
                continue
            if letters and letters[-1] == ch:
                continue
            letters.append(ch)
            index.append(i)
    return "".join(letters), tuple(index)


def skeleton(text: str) -> str:
    return skeleton_with_map(text)[0]


def find_phrase(text: str, phrase: str, not_followed_by: tuple[str, ...] = ()) -> list[tuple[int, int]]:
    """Every place `phrase` appears in `text`, as (start, end) indexes into the original `text`.

    `not_followed_by` drops a match when one of those phrases comes straight after it: "رسوم الإدارة" must not
    match inside "رسوم إدارة العقار".
    """
    skel, index = skeleton_with_map(text)
    wanted = skeleton(phrase)
    banned = tuple(s for s in (skeleton(p) for p in not_followed_by) if s)
    if not wanted:
        return []
    found = []
    pos = skel.find(wanted)
    while pos != -1:
        after = pos + len(wanted)
        if not any(skel.startswith(b, after) for b in banned):
            found.append((index[pos], index[after - 1] + 1))
        pos = skel.find(wanted, pos + 1)
    return found


def contains(text: str, phrase: str) -> bool:
    return skeleton(phrase) in skeleton(text)


def squash(text: str, limit: int = 220) -> str:
    """One line of the original text, for a quote."""
    one = re.sub(r"\s+", " ", text).strip()
    return one if len(one) <= limit else one[: limit - 1] + "…"
