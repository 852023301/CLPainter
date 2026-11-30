"""The version hot path is a point lookup, independent of row count and worker."""

from pathlib import Path
import sqlite3

from alembic import command
from alembic.config import Config
import pytest
from sqlalchemy import create_engine, event, inspect

from CLPainter.web.backend.app.db import base, models
from CLPainter.web.backend.app.screener.freshness import screener_data_version, screener_read_snapshot


def version(engine):
    with screener_read_snapshot(engine) as session:
        return screener_data_version(session)


@pytest.fixture
def database(tmp_path):
    path = tmp_path / "snapshot.db"
    engine = create_engine(f"sqlite:///{path}")
    models.Base.metadata.create_all(engine)
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO instrument (id, market, asset_class, code, name, display_name, price_precision) "
                   "VALUES (1, 'cn', 'stock', 'A', 'Alpha', 'Alpha', 2)")
        db.execute("INSERT INTO cl_state_snapshot (instrument_id, frequency, scope) VALUES (1, '1day', 'bi')")
    yield engine, path
    engine.dispose()


def test_version_never_scans_source_tables_even_on_cold_worker(database):
    engine, _ = database
    engine.dispose()
    reads = []

    def capture(conn, cursor, statement, parameters, context, many):
        if statement.lstrip().upper().startswith("SELECT"):
            reads.append(statement.lower())

    event.listen(engine, "before_cursor_execute", capture)
    try:
        version(engine)
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert len(reads) == 1
    assert "screener_revision" in reads[0] and "cl_state_snapshot" not in reads[0] and "instrument" not in reads[0]


def test_external_sql_noop_rollback_commit_and_restart(database):
    engine, path = database
    initial = version(engine)
    with sqlite3.connect(path) as writer:
        writer.execute("UPDATE cl_state_snapshot SET macd_water_state = macd_water_state, calculated_at='2026-01-01'")
        writer.execute("UPDATE instrument SET name=name, price_precision=3")
        writer.commit()
        assert version(engine) == initial
        writer.execute("UPDATE cl_state_snapshot SET macd_water_state=1")
        assert version(engine) == initial
        writer.rollback()
        assert version(engine) == initial
        writer.execute("UPDATE cl_state_snapshot SET macd_water_state=1")
        writer.commit()
    changed = version(engine)
    assert changed != initial
    engine.dispose()
    assert version(engine) == changed


def test_insert_delete_on_both_sources_invalidate_without_app_hooks(database):
    engine, path = database
    previous = version(engine)
    with sqlite3.connect(path) as writer:
        for sql in (
            "INSERT INTO instrument (id, market, asset_class, code, name, display_name, price_precision) "
            "VALUES (2, 'cn', 'stock', 'B', 'Beta', 'Beta', 2)",
            "INSERT INTO cl_state_snapshot (instrument_id, frequency, scope) VALUES (2, '1day', 'bi')",
            "DELETE FROM cl_state_snapshot WHERE instrument_id=2",
            "DELETE FROM instrument WHERE id=2",
        ):
            writer.execute(sql)
            writer.commit()
            current = version(engine)
            assert current != previous
            previous = current


def test_every_selectable_state_is_watched(database, monkeypatch):
    from CLPainter.web.backend.app._config import logging_config

    monkeypatch.setattr(logging_config, "setup_logger", lambda: None)
    from CLPainter.web.backend.app.api.api_v1.endpoints.test_api import _SCREENER_STATE_LIMITS

    engine, path = database
    with sqlite3.connect(path) as writer:
        for field in _SCREENER_STATE_LIMITS:
            before = version(engine)
            writer.execute(f"UPDATE cl_state_snapshot SET {field}=1")
            writer.commit()
            assert version(engine) != before, f"New screener input {field} is missing from the revision triggers"


def test_revision_migration_roundtrip_with_populated_tables(tmp_path, monkeypatch):
    path = tmp_path / "migrate.db"
    engine = create_engine(f"sqlite:///{path}")
    monkeypatch.setattr(base, "engine", engine)
    config = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    previous = "a01d534f918c"
    command.upgrade(config, previous)
    with sqlite3.connect(path) as writer:
        writer.execute("INSERT INTO instrument (id, market, asset_class, code, name, display_name, price_precision) "
                       "VALUES (1, 'cn', 'stock', 'A', 'Alpha', 'Alpha', 2)")
        writer.execute("INSERT INTO cl_state_snapshot (instrument_id, frequency, scope) VALUES (1, '1day', 'bi')")
    command.upgrade(config, "head")
    assert "screener_revision" in inspect(engine).get_table_names()
    old = version(engine)
    with sqlite3.connect(path) as writer:
        triggers = writer.execute("SELECT name FROM sqlite_schema WHERE type='trigger' AND name LIKE 'screener_rev_%'")
        assert {row[0] for row in triggers} == {
            f"screener_rev_{table}_{operation}" for table in ("instrument", "cl_state_snapshot")
            for operation in ("insert", "update", "delete")
        }
        writer.execute("UPDATE cl_state_snapshot SET macd_water_state=2")
    assert version(engine) != old
    command.downgrade(config, previous)
    assert "screener_revision" not in inspect(engine).get_table_names()
    with sqlite3.connect(path) as writer:
        assert writer.execute("SELECT macd_water_state FROM cl_state_snapshot").fetchall() == [(2,)]
        assert not writer.execute(
            "SELECT name FROM sqlite_schema WHERE type='trigger' AND name LIKE 'screener_rev_%'"
        ).fetchall()
        writer.execute("UPDATE cl_state_snapshot SET macd_water_state=1")
    command.upgrade(config, "head")
    assert version(engine) != old
    engine.dispose()
