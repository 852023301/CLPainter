"""Add the stroke-window MACD golden/death cross and its screener revision input."""

from alembic import op

from CLPainter.web.backend.app.db.screener_revision_v2 import DROP_SNAPSHOT_UPDATE, snapshot_update_sql
from CLPainter.web.backend.app.db.screener_revision_v3 import SNAPSHOT_UPDATE

revision = "ab125f7906ce"
down_revision = "f9c6b21a47de"
branch_labels = None
depends_on = None

_BUMP_VERSION = "UPDATE screener_revision SET token=lower(hex(randomblob(32))) WHERE singleton=1"


def upgrade() -> None:
    op.execute(_BUMP_VERSION)
    op.execute("ALTER TABLE cl_state_snapshot ADD COLUMN macd_cross_type INTEGER "
               "CONSTRAINT ck_cl_state_snapshot_macd_cross CHECK (macd_cross_type IN (0, 1, 2))")
    op.execute(DROP_SNAPSHOT_UPDATE)
    op.execute(SNAPSHOT_UPDATE)


def downgrade() -> None:
    op.execute(_BUMP_VERSION)
    op.execute(DROP_SNAPSHOT_UPDATE)
    op.execute("ALTER TABLE cl_state_snapshot DROP COLUMN macd_cross_type")
    op.execute(snapshot_update_sql(include_cross_rejection=True))
