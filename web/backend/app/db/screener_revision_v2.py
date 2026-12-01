"""Revision triggers after adding the MACD cross-rejection column."""

from sqlalchemy import DDL, MetaData, Table, event

from .screener_revision_v1 import VERSION_INPUTS, revision_table as revision_table_v1


DROP_SNAPSHOT_UPDATE = "DROP TRIGGER screener_rev_cl_state_snapshot_update"


def snapshot_update_sql(*, include_cross_rejection: bool) -> str:
    fields = VERSION_INPUTS["cl_state_snapshot"] + (("macd_cross_rejection_type",) if include_cross_rejection else ())
    changed = " OR ".join(f"OLD.{field} IS NOT NEW.{field}" for field in fields)
    return (f"CREATE TRIGGER screener_rev_cl_state_snapshot_update AFTER UPDATE ON cl_state_snapshot WHEN {changed} "
            "BEGIN UPDATE screener_revision SET token = lower(hex(randomblob(32))) WHERE singleton = 1; END")


def revision_table(metadata: MetaData) -> Table:
    table = revision_table_v1(metadata)
    event.listen(table, "after_create", DDL(DROP_SNAPSHOT_UPDATE))
    event.listen(table, "after_create", DDL(snapshot_update_sql(include_cross_rejection=True)))
    return table
