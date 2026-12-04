"""Add tail volume type as a nullable, versioned screener input."""

from alembic import op

from CLPainter.web.backend.app.db.screener_revision_v2 import DROP_SNAPSHOT_UPDATE
from CLPainter.web.backend.app.db.screener_revision_v4 import SNAPSHOT_UPDATE as PREVIOUS_UPDATE
from CLPainter.web.backend.app.db.screener_revision_v5 import SNAPSHOT_UPDATE

revision = "a6d30f9c8752"
down_revision = "c4e8b12a0d73"
branch_labels = None
depends_on = None

_BUMP = "UPDATE screener_revision SET token=lower(hex(randomblob(32))) WHERE singleton=1"


def upgrade() -> None:
    op.execute(_BUMP)
    op.execute(
        "ALTER TABLE cl_state_snapshot ADD COLUMN tail_volume_type INTEGER "
        "CONSTRAINT ck_cl_state_snapshot_tail_volume CHECK (tail_volume_type IN (0, 1, 2))"
    )
    op.execute(DROP_SNAPSHOT_UPDATE)
    op.execute(SNAPSHOT_UPDATE)


def downgrade() -> None:
    op.execute(_BUMP)
    op.execute(DROP_SNAPSHOT_UPDATE)
    op.execute("ALTER TABLE cl_state_snapshot DROP COLUMN tail_volume_type")
    op.execute(PREVIOUS_UPDATE)
