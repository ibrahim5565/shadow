import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from config import settings as cfg


@pytest.fixture(autouse=True)
def isolate_unrelated_tests_from_unavailable_news_calendar(request, monkeypatch):
    """Existing strategy unit tests model an available calendar; news-gate tests override False."""
    if request.module.__name__.endswith("test_overfit_controls"):
        return
    monkeypatch.setattr(cfg, "NEWS_CALENDAR_DATA_AVAILABLE", True)
