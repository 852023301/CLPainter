"""Frozen SQLite DDL shared by migration d41f67b029ac and fresh metadata.create_all databases."""

from sqlalchemy import CheckConstraint, Column, DDL, Integer, MetaData, String, Table, event


# These are the inputs to realtime selection and its returned metadata, not all columns in the database.
# If a future migration rebuilds either source table or changes its inputs, reinstall the appropriate triggers.
VERSION_INPUTS = {
    "instrument": ("id", "market", "asset_class", "code", "name", "display_name"),
    "cl_state_snapshot": (
        "instrument_id", "frequency", "scope", "relative_pivot_position", "relative_previous_pivot_position",
        "last_structure_right_type", "second_point_type", "quasi_second_point_type", "third_point_type",
        "quasi_third_point_type", "second_third_combined_type", "macd_water_state",
    ),
}


def revision_table(metadata: MetaData) -> Table:
    table = Table(
        "screener_revision", metadata,
        Column("singleton", Integer, primary_key=True),
        Column("token", String(64), nullable=False),
        CheckConstraint("singleton = 1", name="ck_screener_revision_singleton"),
    )
    # Random, not a timestamp/counter: two writable copies of a backup must not reuse a token on diverging writes.
    token = "lower(hex(randomblob(32)))"
    seed = f"INSERT INTO screener_revision (singleton, token) VALUES (1, {token})"
    event.listen(table, "after_create", DDL(seed))
    for source, fields in VERSION_INPUTS.items():
        changed = " OR ".join(f"OLD.{field} IS NOT NEW.{field}" for field in fields)
        for operation in ("INSERT", "UPDATE", "DELETE"):
            name = f"screener_rev_{source}_{operation.lower()}"
            when = f" WHEN {changed}" if operation == "UPDATE" else ""
            event.listen(table, "after_create", DDL(
                f"CREATE TRIGGER {name} AFTER {operation} ON {source}{when} "
                f"BEGIN UPDATE screener_revision SET token = {token} WHERE singleton = 1; END"
            ))
            event.listen(table, "before_drop", DDL(f"DROP TRIGGER IF EXISTS {name}"))
    return table
