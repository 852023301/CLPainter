"""Track changes to realtime screener inputs within their writing transaction."""

from alembic import op
from sqlalchemy import MetaData

from CLPainter.web.backend.app.db.screener_revision_v1 import revision_table

revision = "d41f67b029ac"
down_revision = "a01d534f918c"
branch_labels = None
depends_on = None


def upgrade() -> None:
    revision_table(MetaData()).create(op.get_bind())


def downgrade() -> None:
    revision_table(MetaData()).drop(op.get_bind())
