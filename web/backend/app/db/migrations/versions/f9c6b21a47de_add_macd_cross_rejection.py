"""Add the closed-bar MACD cross rejection without rebuilding the snapshot table."""

from alembic import op

from CLPainter.web.backend.app.db.screener_revision_v2 import DROP_SNAPSHOT_UPDATE, snapshot_update_sql

revision = "f9c6b21a47de"
down_revision = "d41f67b029ac"
branch_labels = None
depends_on = None


# Begin SQLite's write transaction before DDL (including with sqlite3 legacy transaction control).
# Readers must see the column, its version trigger and the invalidated token together.
_BUMP_VERSION = "UPDATE screener_revision SET token=lower(hex(randomblob(32))) WHERE singleton=1"


def upgrade() -> None:
    op.execute(_BUMP_VERSION)
    op.execute("ALTER TABLE cl_state_snapshot ADD COLUMN macd_cross_rejection_type INTEGER "
               "CONSTRAINT ck_cl_state_snapshot_macd_rejection CHECK (macd_cross_rejection_type IN (0, 1, 2))")
    op.execute(DROP_SNAPSHOT_UPDATE)
    op.execute(snapshot_update_sql(include_cross_rejection=True))


def downgrade() -> None:
    op.execute(_BUMP_VERSION)
    op.execute(DROP_SNAPSHOT_UPDATE)
    op.execute("ALTER TABLE cl_state_snapshot DROP COLUMN macd_cross_rejection_type")
    op.execute(snapshot_update_sql(include_cross_rejection=False))
