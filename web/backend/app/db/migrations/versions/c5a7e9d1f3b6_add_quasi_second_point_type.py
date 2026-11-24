"""Add quasi second point type.

Revision ID: c5a7e9d1f3b6
Revises: a8e4c1d6f0b3
"""

import sqlalchemy as sa
from alembic import op


revision = "c5a7e9d1f3b6"
down_revision = "a8e4c1d6f0b3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("cl_state_snapshot", schema=None) as batch_op:
        batch_op.add_column(
            sa.Column(
                "quasi_second_point_type",
                sa.Integer(),
                nullable=True,
                comment="最后一笔的类二买/类二卖类型：NULL=无法判断，0=都不是，1=类二买，2=类二卖",
            )
        )
        batch_op.create_check_constraint(
            "ck_cl_state_snapshot_quasi_second_point",
            "quasi_second_point_type IN (0, 1, 2)",
        )


def downgrade() -> None:
    with op.batch_alter_table("cl_state_snapshot", schema=None) as batch_op:
        batch_op.drop_constraint("ck_cl_state_snapshot_quasi_second_point", type_="check")
        batch_op.drop_column("quasi_second_point_type")
