from datetime import datetime
from typing import Any


def build_snapshot_record(
    cache: Any,
    *,
    code: str,
    frequency: str,
    market: str,
    asset_class: str,
    scope: str = "bi",
    as_of: datetime | None = None,
) -> dict:
    """从已加载的缓存构造一条状态快照记录。"""
    from .fenxing import last_structure_right_type
    from .tail_volume import tail_volume_type
    from .divergence import divergence_type
    from .quasi_second_point import quasi_second_point_type
    from .quasi_third_point import quasi_third_point_type
    from .second_point import second_point_type
    from .second_third_combined import second_third_combined_type
    from .third_point import third_point_type
    from .macd_cache import cached_macd_stats
    from .macd_cross import macd_cross_type
    from .macd_cross_rejection import macd_cross_rejection_type
    from .macd_water import macd_water_state
    from .positions import calculate_positions

    current_position, previous_position = calculate_positions(cache)
    macd_stats = cached_macd_stats(cache)
    return {
        "code": code,
        "frequency": frequency,
        "market": market,
        "asset_class": asset_class,
        "scope": scope,
        "relative_pivot_position": current_position,
        "relative_previous_pivot_position": previous_position,
        "last_structure_right_type": last_structure_right_type(cache),
        "tail_volume_type": tail_volume_type(cache),
        "divergence_type": divergence_type(cache, stats=macd_stats),
        "second_point_type": second_point_type(cache),
        "quasi_second_point_type": quasi_second_point_type(cache),
        "third_point_type": third_point_type(cache),
        "quasi_third_point_type": quasi_third_point_type(cache),
        "second_third_combined_type": second_third_combined_type(cache),
        "macd_water_state": macd_water_state(cache, stats=macd_stats),
        "macd_cross_type": macd_cross_type(cache, stats=macd_stats),
        "macd_cross_rejection_type": macd_cross_rejection_type(
            cache, frequency=frequency, market=market, as_of=as_of, stats=macd_stats,
        ),
    }


def persist_snapshots(records: list[dict], *, prune_missing_30min: bool = False) -> int:
    """批量写入状态快照，返回找不到 instrument 的记录数。"""
    if not records:
        return 0

    from sqlalchemy import delete, func, select
    from sqlalchemy.dialects.sqlite import insert
    from sqlalchemy.orm import Session

    from ..db.base import engine
    from ..db.models import ClStateSnapshot, Instrument

    with Session(engine) as session:
        instruments = session.scalars(select(Instrument)).all()
        instrument_ids = {
            (instrument.market, instrument.asset_class, instrument.code): instrument.id
            for instrument in instruments
        }

        values = []
        missing = 0
        for record in records:
            instrument_id = instrument_ids.get(
                (record["market"], record["asset_class"], record["code"])
            )
            if instrument_id is None:
                missing += 1
                continue
            values.append({
                "instrument_id": instrument_id,
                "frequency": record["frequency"],
                "scope": record["scope"],
                "relative_pivot_position": record["relative_pivot_position"],
                "relative_previous_pivot_position": record["relative_previous_pivot_position"],
                "last_structure_right_type": record["last_structure_right_type"],
                "tail_volume_type": record["tail_volume_type"],
                "divergence_type": record["divergence_type"],
                "second_point_type": record["second_point_type"],
                "quasi_second_point_type": record["quasi_second_point_type"],
                "third_point_type": record["third_point_type"],
                "quasi_third_point_type": record["quasi_third_point_type"],
                "second_third_combined_type": record["second_third_combined_type"],
                "macd_water_state": record["macd_water_state"],
                "macd_cross_type": record["macd_cross_type"],
                "macd_cross_rejection_type": record["macd_cross_rejection_type"],
            })

        if prune_missing_30min and not missing:
            covered = {
                record["code"] for record in records
                if (record["market"], record["asset_class"], record["frequency"]) == ("cn", "stock", "30min")
            }
            stale_ids = select(Instrument.id).where(
                Instrument.market == "cn", Instrument.asset_class == "stock", Instrument.code.not_in(covered),
            )
            session.execute(delete(ClStateSnapshot).where(
                ClStateSnapshot.frequency == "30min", ClStateSnapshot.instrument_id.in_(stale_ids),
            ))

        for start in range(0, len(values), 500):
            statement = insert(ClStateSnapshot).values(values[start:start + 500])
            statement = statement.on_conflict_do_update(
                index_elements=["instrument_id", "frequency", "scope"],
                set_={
                    "relative_pivot_position": statement.excluded.relative_pivot_position,
                    "relative_previous_pivot_position": statement.excluded.relative_previous_pivot_position,
                    "last_structure_right_type": statement.excluded.last_structure_right_type,
                    "tail_volume_type": statement.excluded.tail_volume_type,
                    "divergence_type": statement.excluded.divergence_type,
                    "second_point_type": statement.excluded.second_point_type,
                    "quasi_second_point_type": statement.excluded.quasi_second_point_type,
                    "third_point_type": statement.excluded.third_point_type,
                    "quasi_third_point_type": statement.excluded.quasi_third_point_type,
                    "second_third_combined_type": statement.excluded.second_third_combined_type,
                    "macd_water_state": statement.excluded.macd_water_state,
                    "macd_cross_type": statement.excluded.macd_cross_type,
                    "macd_cross_rejection_type": statement.excluded.macd_cross_rejection_type,
                    "calculated_at": func.current_timestamp(),
                },
            )
            session.execute(statement)
        session.commit()

    return missing
