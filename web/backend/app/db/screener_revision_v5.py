"""Frozen update trigger for snapshots including stroke endpoint volume."""

from sqlalchemy import DDL, MetaData, Table, event

from .screener_revision_v1 import VERSION_INPUTS, revision_table as revision_table_v1
from .screener_revision_v2 import DROP_SNAPSHOT_UPDATE


_FIELDS = VERSION_INPUTS["cl_state_snapshot"] + (
    "macd_cross_rejection_type",
    "macd_cross_type",
    "divergence_type",
    "tail_volume_type",
)
_CHANGED = " OR ".join(f"OLD.{field} IS NOT NEW.{field}" for field in _FIELDS)
SNAPSHOT_UPDATE = (
    f"CREATE TRIGGER screener_rev_cl_state_snapshot_update AFTER UPDATE ON cl_state_snapshot WHEN {_CHANGED} "
    "BEGIN UPDATE screener_revision SET token = lower(hex(randomblob(32))) WHERE singleton = 1; END"
)


def revision_table(metadata: MetaData) -> Table:
    table = revision_table_v1(metadata)
    event.listen(table, "after_create", DDL(DROP_SNAPSHOT_UPDATE))
    event.listen(table, "after_create", DDL(SNAPSHOT_UPDATE))
    return table
