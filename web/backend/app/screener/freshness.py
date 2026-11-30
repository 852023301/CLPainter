"""Read-only access to the version of realtime screener inputs."""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from ..db.models import screener_revision


@contextmanager
def screener_read_snapshot(engine: Engine) -> Iterator[Session]:
    """Keep result rows and their version in one SQLite read snapshot."""
    with engine.connect() as connection, connection.begin():
        if connection.dialect.name == "sqlite" and not connection.connection.driver_connection.in_transaction:
            connection.exec_driver_sql("BEGIN")
        with Session(bind=connection) as session:
            yield session


def screener_data_version(session: Session) -> str:
    """Read the token maintained by SQLite in the same transaction as each relevant change."""
    token = session.execute(select(screener_revision.c.token).where(screener_revision.c.singleton == 1)).scalar_one()
    return "screener-v1:" + token
