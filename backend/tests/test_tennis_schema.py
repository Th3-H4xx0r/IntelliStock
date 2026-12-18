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
    "TennisQuotes": ("fixture_key",),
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
