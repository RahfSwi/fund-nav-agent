"""Render a bounded page image or a source excerpt from the actual uploaded PDF."""
import re
import unicodedata

import pymupdf


def normalize(text):
    return "".join(ch for ch in unicodedata.normalize("NFKD", text) if ch.isalnum() and ch != "ـ")


def locate(page, quote, *, padded=True):
    needle = normalize(quote)
    if len(needle) < 12:
        return None
    # Keep both text direction and PDF word boundaries when mapping back to the page.
    words = page.get_text("words")[:18000]
    text, boxes = [], []
    for word in words:
        fragment = normalize(word[4])
        text.append(fragment)
        boxes.extend([word[:4]] * len(fragment))
    joined = "".join(text)
    start = joined.find(needle)
    if start < 0 or joined.find(needle, start + 1) >= 0:
        return None
    area = pymupdf.Rect(boxes[start])
    for box in boxes[start:start + len(needle)]:
        area |= pymupdf.Rect(box)
    return ((area + (-8, -4, 8, 4)) if padded else area) & page.rect


def features(text):
    text = "".join(str(unicodedata.decimal(ch)) if ch.isdecimal() else ch
                   for ch in unicodedata.normalize("NFKD", text)
                   if not unicodedata.combining(ch) and ch != "ـ")
    text = re.sub(r"(?<=\d),(?=\d{3}(?:\D|$))", "", text.replace("٫", ".").replace("٬", ","))
    numbers = set(re.findall(r"\d+(?:\.\d+)?", text))
    words = set(re.findall("[ء-ي]{3,}", text))
    return numbers, words


COMMON_WORDS = features("الصندوق صندوق رسوم أتعاب سنويا سنوية قيمة إجمالي أصول صافي ريال ألف واحد مرة نسبة على حسب تبلغ بشكل سنوي بحد أقصى تدفع تخصم")[1]


def approximate_area(page, tables, quote, value):
    numbers, words = features(quote)
    numbers = numbers or features(value)[0]
    words -= COMMON_WORDS
    if not numbers or len(words) < 2:
        return None
    regions = []
    for table in tables:
        for row in table.rows:
            rect = pymupdf.Rect(row.bbox)
            regions.append((rect, page.get_textbox(rect)))
    for block in page.get_text("blocks"):
        rect = pymupdf.Rect(block[:4])
        if not any(rect.intersects(pymupdf.Rect(table.bbox)) for table in tables):
            regions.append((rect, block[4]))
    matches = []
    for rect, text in regions:
        region_numbers, region_words = features(text)
        overlap = len(words & region_words)
        if numbers <= region_numbers and overlap >= 2 and overlap >= .6 * len(words):
            if rect.height > .12 * page.rect.height or len(text.split()) > 65:
                return None
            matches.append(rect)
    return matches[0] if len(matches) == 1 else None


def highlight_source(page, quote, value=""):
    area = locate(page, quote, padded=False)
    tables = page.find_tables().tables
    if not area or area.height > page.rect.height * 0.12:
        area = approximate_area(page, tables, quote, value)
        if area:
            page.draw_rect(area, color=None, fill=(1, .83, .18), fill_opacity=.32)
        return
    for table in tables:
        if not pymupdf.Rect(table.bbox).intersects(area):
            continue
        rows = [pymupdf.Rect(row.bbox) for row in table.rows]
        matches = [row for row in rows if (row + (-1, -1, 1, 1)).contains(area)]
        if len(matches) != 1:
            return
        area = matches[0]
        break
    page.draw_rect(area, color=None, fill=(1, .83, .18), fill_opacity=.32)


def render_source(pdf, page_number, quote, full, value=""):
    with pymupdf.open(stream=pdf, filetype="pdf") as document:
        if not 1 <= page_number <= len(document):
            raise ValueError("Page outside document")
        page = document[page_number - 1]
        if page.rect.is_empty:
            raise ValueError("Empty page")
        clip = None if full else locate(page, quote)
        if not full and clip is None:
            return None
        if full and quote:
            try:
                highlight_source(page, quote, value)
            except (ValueError, RuntimeError, IndexError, TypeError):
                # A page can still render even when its text or table geometry is unusable.
                pass
        box = clip or page.rect
        zoom = min(2.3, 1600 / max(box.width, box.height, 1))
        return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), clip=clip,
                               colorspace=pymupdf.csRGB, alpha=False).tobytes("jpeg")
