"""The text of each page of a PDF, in memory only. Nothing is written to disk.

pypdf parses each page's content stream in pure Python (about 0.2 s a page), so a 38-page document takes ten seconds
on one core. The pages are split between worker processes instead. The text is the same pypdf text, so the rules
that were tuned on it still apply; a test checks the parallel and the serial readings are identical.
"""
import io
import os
import threading
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from pathlib import Path

from pypdf import PdfReader

from .arabic import normalize_digits

WORKERS = max(1, min(8, (os.cpu_count() or 2) - 1))
_pool: ProcessPoolExecutor | None = None
_lock = threading.Lock()


def _extract(data: bytes, start: int, stop: int) -> list[str]:
    """Pages [start, stop), digits normalised to 0-9. Runs in a worker process."""
    reader = PdfReader(io.BytesIO(data))
    return [normalize_digits(reader.pages[i].extract_text() or "") for i in range(start, stop)]


def _noop(_: int) -> int:
    return os.getpid()


def _get_pool() -> ProcessPoolExecutor:
    global _pool
    with _lock:
        if _pool is None:
            _pool = ProcessPoolExecutor(max_workers=WORKERS)
        return _pool


def warm_up() -> None:
    """Start the workers now, so the first document does not wait for them."""
    if WORKERS > 1:
        list(_get_pool().map(_noop, range(WORKERS)))


def shutdown() -> None:
    global _pool
    with _lock:
        if _pool is not None:
            _pool.shutdown(wait=False, cancel_futures=True)
            _pool = None


def read_pages(source: bytes | str | Path, parallel: bool = True) -> list[str]:
    """One string per page (page 1 is index 0), digits normalised to 0-9."""
    data = source if isinstance(source, bytes) else Path(source).read_bytes()
    count = len(PdfReader(io.BytesIO(data)).pages)
    if not parallel or WORKERS < 2 or count < 6:
        return _extract(data, 0, count)
    step = -(-count // (WORKERS * 2))                      # about two chunks per worker, so a slow page does not stall one
    starts = list(range(0, count, step))
    try:
        parts = list(_get_pool().map(_extract, [data] * len(starts), starts, [min(s + step, count) for s in starts]))
    except (BrokenProcessPool, OSError):                    # no workers available: do it here, slowly
        shutdown()
        return _extract(data, 0, count)
    return [text for part in parts for text in part]
