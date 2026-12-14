from datetime import datetime, timezone

from app.main import json_safe_datetime


def test_json_safe_datetime_handles_none():
    assert json_safe_datetime(None) is None


def test_json_safe_datetime_returns_utc_iso_string():
    value = datetime(2026, 1, 1, tzinfo=timezone.utc)
    assert json_safe_datetime(value).startswith("2026-01-01T00:00:00")
