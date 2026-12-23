from concurrent.futures.process import BrokenProcessPool
from pathlib import Path

from src.services.terms_reader import pdf_text

SAMPLE = Path(__file__).resolve().parent.parent / "samples" / "terms" / "SNB-Capital-Real-Estate-Fund-Terms-AR.pdf"


def test_the_parallel_reading_is_the_same_text_as_the_serial_one():
    serial = pdf_text.read_pages(SAMPLE, parallel=False)
    assert pdf_text.read_pages(SAMPLE) == serial and len(serial) == 38


def test_if_the_workers_cannot_start_it_still_reads(monkeypatch):
    def broken():
        raise BrokenProcessPool("no workers")
    monkeypatch.setattr(pdf_text, "_get_pool", broken)
    assert pdf_text.read_pages(SAMPLE) == pdf_text.read_pages(SAMPLE, parallel=False)
