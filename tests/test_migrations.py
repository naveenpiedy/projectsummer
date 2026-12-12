"""Exercise upgrade paths without modifying any library outside the test."""

import pytest

from projectsummer.core import db, migrations
from projectsummer.core.migrations import Migration


def test_migrations_preserve_data_and_run_once(empty_conn, monkeypatch):
    migrations.check()
    empty_conn.execute("CREATE TABLE example AS SELECT 42 AS id")
    current = migrations.latest()
    steps = (
        Migration(current + 1, "add text", ("ALTER TABLE example ADD COLUMN note VARCHAR",)),
        Migration(current + 2, "populate", ("UPDATE example SET note = 'saved'",)),
    )
    monkeypatch.setattr(migrations, "MIGRATIONS", steps)
    db.init_schema(empty_conn)
    db.init_schema(empty_conn)
    assert db.schema_version(empty_conn) == str(current + 2)
    assert empty_conn.execute("SELECT * FROM example").fetchall() == [(42, "saved")]


def test_migration_rolls_back_data_and_version(empty_conn, monkeypatch):
    current = migrations.latest()
    step = Migration(current + 1, "broken", ("DELETE FROM sync_state", "ALTER TABLE absent ADD COLUMN x INT"))
    monkeypatch.setattr(migrations, "MIGRATIONS", (step,))
    with pytest.raises(db.MigrationError):
        db.init_schema(empty_conn)
    assert db.schema_version(empty_conn) == str(current)


def test_unknown_newer_version_is_untouched(empty_conn):
    empty_conn.execute("UPDATE sync_state SET value = '999' WHERE key = 'schema_version'")
    with pytest.raises(db.SchemaVersionError):
        db.init_schema(empty_conn)
    assert db.schema_version(empty_conn) == "999"
