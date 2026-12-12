"""Shared fixtures.

Every test runs against an in-memory DuckDB seeded with a handful of synthetic
films -- no personal library data is needed to exercise the code.
"""

from __future__ import annotations

import os

# Typer forces coloured help when GITHUB_ACTIONS, FORCE_COLOR or PY_COLORS is
# set, and the escape codes split strings like "--genre" that the CLI tests
# look for. It reads this switch once, at import, so it must be set before
# anything imports Typer.
os.environ["_TYPER_FORCE_DISABLE_TERMINAL"] = "1"

import pytest
from export_fixture import write_export

from projectsummer.core import db, registry

# tmdb_id, title, year, runtime, genres, directors, on_watchlist, watched
SAMPLE_FILMS = [
    (27205, "Inception", 2010, 148, ["Action", "Science Fiction"], ["Christopher Nolan"], False, True),
    (694, "The Shining", 1980, 144, ["Horror", "Thriller"], ["Stanley Kubrick"], True, False),
    (11324, "Shutter Island", 2010, 138, ["Thriller", "Mystery"], ["Martin Scorsese"], True, False),
    (1026, "The Others", 2001, 101, ["Horror", "Mystery"], ["Alejandro Amenabar"], True, False),
    (348, "Alien", 1979, 117, ["Horror", "Science Fiction"], ["Ridley Scott"], True, False),
    (238, "The Godfather", 1972, 175, ["Drama", "Crime"], ["Francis Ford Coppola"], True, True),
]


@pytest.fixture(autouse=True)
def isolated_settings(monkeypatch, tmp_path):
    """Tests opt into reading their own settings in test_config."""
    from projectsummer import config

    monkeypatch.setattr(config, "data_dir", lambda: tmp_path / config.APP_NAME)
    monkeypatch.setattr(config, "_env_loaded", True)
    for key in (config.DB_PATH_ENV, config.TMDB_TOKEN_ENV, config.USERNAME_ENV,
                config.MCP_READ_ONLY_ENV, registry.PLUGIN_PATH_ENV):
        monkeypatch.delenv(key, raising=False)


@pytest.fixture(autouse=True)
def restore_registry():
    """Put the plugin registry back as each test found it.

    Discovery adds plugins and never removes them, which is right for a
    process that discovers once. Across tests it is not: a throwaway plugin
    loaded by one test would otherwise turn up as a CLI command or MCP tool
    in the next.
    """
    saved = dict(registry.all_plugins())
    yield
    registry.clear()
    registry._REGISTRY.update(saved)


@pytest.fixture
def conn():
    """An in-memory database with the schema applied and sample films loaded."""
    db.close_connection()
    connection = db.get_connection(":memory:")
    connection.executemany(
        """
        INSERT INTO films
            (tmdb_id, title, year, runtime, genres, directors, on_watchlist, watched)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        SAMPLE_FILMS,
    )
    yield connection
    db.close_connection()


@pytest.fixture
def empty_conn():
    """An in-memory database with the schema applied but no rows."""
    db.close_connection()
    connection = db.get_connection(":memory:")
    yield connection
    db.close_connection()


@pytest.fixture
def export(tmp_path):
    """A miniature Letterboxd export on disk. See `export_fixture`."""
    return write_export(tmp_path / "export")
