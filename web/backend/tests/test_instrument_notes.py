"""Shared notes: use real HTTP and disposable SQLite databases, never the service DB."""

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
import os
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, event, inspect, text
from sqlalchemy.orm import Session

from CLPainter.web.backend.app.db import base, models


def test_gunicorn_service_import_registers_shared_notes(tmp_path):
    """The service launches app.main:app, not the fully qualified package used by most tests."""
    backend = Path(__file__).resolve().parents[1]
    env = {
        **os.environ,
        "PYTHONPATH": os.pathsep.join([str(backend.parents[2]), os.environ.get("PYTHONPATH", "")]),
        "APP_ENV": "development",
        "DATA_DIR": str(tmp_path / "pv_data"),
        "OLD_DATA_DIR": str(tmp_path / "old_pv_data"),
        "CACHE_DUMP_DIR": str(tmp_path / "dump/curated"),
        "DB_PATH": str(tmp_path / "instrument.db"),
        "LOG_FILE": str(tmp_path / "startup.log"),
    }
    check = (
        "from app.main import app; "
        "from app.api.api_v1.endpoints import instrument_notes, test_api; "
        "assert instrument_notes.Instrument is test_api.Instrument; "
        "assert {m for r in app.routes if r.path == '/api/v1/instruments/{instrument_id}/notes' "
        "for m in r.methods} == {'GET', 'POST'}"
    )
    result = subprocess.run(
        [sys.executable, "-c", check], cwd=backend, env=env, capture_output=True, text=True, timeout=45
    )
    assert result.returncode == 0, result.stderr


@pytest.fixture
def client(tmp_path, monkeypatch):
    from CLPainter.web.backend.app.api.api_v1.endpoints import instrument_notes
    from CLPainter.web.backend.app.api.api_v1.api import api_router

    engine = create_engine(f"sqlite:///{tmp_path / 'notes.db'}", connect_args={"check_same_thread": False})
    event.listen(engine, "connect", base.configure_sqlite_pragma)
    monkeypatch.setattr(instrument_notes, "engine", engine)
    base.Base.metadata.create_all(engine)
    with Session(engine) as session, session.begin():
        for kind in ("stock", "index"):
            session.add(models.Instrument(code="000001SZ", name=kind, market="cn", asset_class=kind))
    app = FastAPI()
    app.include_router(api_router, prefix="/api/v1")
    with TestClient(app) as http:
        yield http
    engine.dispose()


def url(instrument=1):
    return f"/api/v1/instruments/{instrument}/notes"


def body(content="观察记录"):
    return {"request_id": str(uuid4()), "content": content}


def test_notes_shared_isolated_and_append_only(client):
    assert client.get(url()).json() == {"items": [], "next_before_id": None}
    start = datetime.now(timezone.utc) - timedelta(seconds=2)
    data = body("  第一行\n<b>纯文本</b>  ")
    created = client.post(url(), json=data)
    assert created.status_code == 201
    note = created.json()
    assert note["content"] == data["content"].strip() and note["instrument_id"] == 1
    stamp = datetime.fromisoformat(note["created_at"].replace("Z", "+00:00"))
    assert stamp.utcoffset() == timedelta(0) and start <= stamp <= datetime.now(timezone.utc) + timedelta(seconds=1)
    assert client.get(url(), params={"frequency": "1week"}).json()["items"] == [note]
    assert client.get(url(2)).json()["items"] == []
    assert client.get(url(999)).status_code == client.post(url(999), json=body()).status_code == 404
    assert "no-store" in client.get(url()).headers["cache-control"]
    for method in ("DELETE", "PUT", "PATCH"):
        for target in (url(), f"{url()}/{note['id']}"):
            assert client.request(method, target).status_code in (404, 405)
    assert client.get(url()).json()["items"] == [note]


def test_registry_cleanup_keeps_notes_without_leaking_to_reused_ids(client):
    from CLPainter.web.backend.app.api.api_v1.endpoints import instrument_notes

    payload = body("保留在原标的")
    old = client.post(url(), json=payload).json()
    with Session(instrument_notes.engine) as session, session.begin():
        session.delete(session.get(models.Instrument, 1))  # metadata sync removes inactive instruments
        session.flush()
        session.add(models.Instrument(id=1, code="OTHER", name="Other", market="cn", asset_class="stock"))
        session.add(models.Instrument(id=3, code="000001SZ", name="Returned", market="cn", asset_class="stock"))
    assert client.get(url()).json()["items"] == []
    stale_page = {"expected_identity": "cn:stock:000001SZ"}
    assert client.get(url(), params=stale_page).status_code == 409
    assert client.post(url(), params=stale_page, json=body("不能写到其他标的")).status_code == 409
    assert client.get(url()).json()["items"] == []
    assert client.get(url(3), params=stale_page).json()["items"] == [{**old, "instrument_id": 3}]
    assert client.post(url(3), json=payload).status_code == 200


def test_idempotent_under_concurrent_requests(client):
    data = body()
    with ThreadPoolExecutor(max_workers=4) as pool:
        responses = list(pool.map(lambda _: client.post(url(), json=data), range(4)))
    assert sorted(r.status_code for r in responses) == [200, 200, 200, 201]
    note = responses[0].json()
    assert all(r.json() == note for r in responses)
    assert client.post(url(), json={**data, "content": "不同内容"}).status_code == 409
    assert client.post(url(2), json=data).status_code == 201
    assert client.get(url()).json()["items"] == [note]


def test_cursor_is_stable_during_new_appends(client):
    old = [client.post(url(), json=body(str(i))).json()["id"] for i in range(23)]
    first = client.get(url()).json()
    assert [n["id"] for n in first["items"]] == old[:2:-1]
    client.post(url(), json=body("another reader adds a note"))
    params = {"before_id": first["next_before_id"]}
    assert params["before_id"] == old[3]
    rest = client.get(url(), params=params).json()
    assert [n["id"] for n in rest["items"]] == old[2::-1] and rest["next_before_id"] is None
    assert client.get(url(2), params=params).json()["items"] == []
    assert client.get(url(), params={"before_id": 0}).status_code == 422


@pytest.mark.parametrize(
    "invalid",
    [
        body("  \n "),
        body("多" * 2001),
        body(12),
        {"content": "无请求标识"},
        {**body(), "created_at": "2001-01-01T00:00:00Z"},
        {**body(), "request_id": "invalid"},
    ],
)
def test_invalid_notes_are_not_saved(client, invalid):
    assert client.post(url(), json=invalid).status_code == 422
    assert client.get(url()).json()["items"] == []


def test_notes_migration_is_additive_and_reversible(tmp_path, monkeypatch):
    engine = create_engine(f"sqlite:///{tmp_path / 'migration.db'}")
    monkeypatch.setattr(base, "engine", engine)
    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    command.upgrade(cfg, "c5a7e9d1f3b6")
    tables = set(inspect(engine).get_table_names())
    command.upgrade(cfg, "head")
    assert set(inspect(engine).get_table_names()) == tables | {"instrument_note"}
    with engine.connect() as conn:
        assert not conn.execute(
            text("select name from sqlite_master where type='trigger' and tbl_name='instrument_note' ")
        ).all()
    command.downgrade(cfg, "c5a7e9d1f3b6")
    assert set(inspect(engine).get_table_names()) == tables
    engine.dispose()
