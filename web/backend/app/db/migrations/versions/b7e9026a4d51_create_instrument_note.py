"""Create the shared instrument note timeline."""

from alembic import op
import sqlalchemy as sa

revision = "b7e9026a4d51"
down_revision = "c5a7e9d1f3b6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "instrument_note",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("market", sa.String(16), nullable=False),
        sa.Column("asset_class", sa.String(32), nullable=False),
        sa.Column("code", sa.String(16), nullable=False),
        sa.Column("request_id", sa.String(36), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), nullable=False, server_default=sa.func.current_timestamp()),
        sa.UniqueConstraint("market", "asset_class", "code", "request_id", name="uq_instrument_note_request"),
    )
    op.create_index(
        "ix_instrument_note_timeline", "instrument_note", ["market", "asset_class", "code", "created_at", "id"]
    )


def downgrade() -> None:
    op.drop_table("instrument_note")
