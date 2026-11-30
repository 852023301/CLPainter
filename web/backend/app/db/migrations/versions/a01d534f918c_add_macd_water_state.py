"""Add latest-bar MACD water state.

Revision ID: a01d534f918c
Revises: b7e9026a4d51
"""

import sqlalchemy as sa
from alembic import op


revision = "a01d534f918c"
down_revision = "b7e9026a4d51"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("cl_state_snapshot", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "macd_water_state",
                sa.Integer(),
                nullable=True,
                comment="最后一根原始K线的MACD水位：NULL=无法判断，0=都不是，1=MACD在水上，2=MACD在水下",
            )
        )
        batch_op.create_check_constraint(
            "ck_cl_state_snapshot_macd_water",
            "macd_water_state IN (0, 1, 2)",
        )


def downgrade() -> None:
    with op.batch_alter_table("cl_state_snapshot", schema=None) as batch_op:
        batch_op.drop_constraint("ck_cl_state_snapshot_macd_water", type_="check")
        batch_op.drop_column("macd_water_state")
