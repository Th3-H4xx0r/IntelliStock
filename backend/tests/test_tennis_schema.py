"""Tennis tables are registered, additive and indexed where they are queried."""
import pytest

from db import schema

TABLES = {
    "TennisAliases": ("status",),
    "TennisFixtures": ("scheduled_start", "status"),
    "TennisForecasts": ("run_type", "status", "scheduled_start", "tour"),
    "TennisGrades": ("forecast_id",),
    "TennisModels": (),
    "TennisObservations": ("provider",),
    "TennisOutcomes": ("fixture_key",),
    "TennisPlayers": (),
    "TennisQuotes": ("fixture_key", "observed_at"),
    "TennisRuns": (),
    "TennisTrades": ("instance_id",),
}


@pytest.mark.parametrize("name,fields", sorted(TABLES.items()))
def test_table_is_registered_with_its_indexes(name, fields):
    assert name in schema.ALL_TABLES
    assert tuple(schema.spec(name).indexed_fields) == fields
    assert schema.spec(name).ddl is None            # the default id/doc shape


def test_quotes_do_not_fire_change_notifications():
    assert schema.spec("TennisQuotes").notify is False
    assert schema.spec("TennisForecasts").notify is True


def test_quotes_are_kept_as_long_as_any_route_can_ask_for_them(monkeypatch):
    from api.tennis_routes import MAX_WINDOW_DAYS

    monkeypatch.delenv("RETAIN_TENNIS_QUOTES_DAYS", raising=False)
    kept = schema.spec("TennisQuotes").retention
    assert (kept.field, kept.days_env, kept.is_column) == ("observed_at", "RETAIN_TENNIS_QUOTES_DAYS", False)
    assert kept.days() >= max(60, MAX_WINDOW_DAYS)          # /tennis/metrics reads a window of up to 400 days
