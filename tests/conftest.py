import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))


def pytest_addoption(parser):
    parser.addoption("--run-slow", action="store_true", help="also run the tests that recalculate the workbook (minutes)")


def pytest_configure(config):
    config.addinivalue_line("markers", "slow: recalculates the whole workbook with a pure-Python Excel engine (about 2.5 minutes each)")


def pytest_collection_modifyitems(config, items):
    if config.getoption("--run-slow"):
        return
    skip = pytest.mark.skip(reason="slow: use --run-slow")
    for item in items:
        if "slow" in item.keywords:
            item.add_marker(skip)
