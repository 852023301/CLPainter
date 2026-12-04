from datetime import date, datetime

from sqlalchemy import CheckConstraint, Date, DateTime, ForeignKey, Index, Integer, JSON, String, Text, UniqueConstraint, func
from sqlalchemy.orm import Mapped, mapped_column, relationship

from CLPainter.web.backend.app.db.base import Base
from CLPainter.web.backend.app.db.screener_revision_v5 import revision_table


class Instrument(Base):
    """图表标的元数据。"""

    __tablename__ = "instrument"
    __table_args__ = (
        UniqueConstraint("market", "asset_class", "code", name="uq_instrument_identity"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    code: Mapped[str] = mapped_column(String(16), nullable=False)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    display_name: Mapped[str] = mapped_column(String(128), nullable=False, default="")
    price_precision: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    market: Mapped[str] = mapped_column(String(16), nullable=False)
    asset_class: Mapped[str] = mapped_column(String(32), nullable=False)
    list_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    delist_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.current_timestamp(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
    )


class InstrumentNote(Base):
    """同一服务实例共享的标的备注；与行情周期、选股方案无关。"""

    __tablename__ = "instrument_note"
    __table_args__ = (
        UniqueConstraint("market", "asset_class", "code", "request_id", name="uq_instrument_note_request"),
        Index("ix_instrument_note_timeline", "market", "asset_class", "code", "created_at", "id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # 元数据同步可能删除、重新登记标的。采用 instrument 的唯一身份，避免同步被备注阻塞或串到复用的 ID。
    market: Mapped[str] = mapped_column(String(16), nullable=False)
    asset_class: Mapped[str] = mapped_column(String(32), nullable=False)
    code: Mapped[str] = mapped_column(String(16), nullable=False)
    request_id: Mapped[str] = mapped_column(String(36), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.current_timestamp())


class WatchlistBoard(Base):
    """用户自选板块。"""

    __tablename__ = "watchlist_board"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.current_timestamp(),
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.current_timestamp(),
        onupdate=func.current_timestamp(),
    )
    instruments: Mapped[list["Instrument"]] = relationship(
        secondary="watchlist_item",
        order_by="watchlist_item.c.sort_order",
        viewonly=True,
    )


class WatchlistItem(Base):
    """自选板块内的标的关联。"""

    __tablename__ = "watchlist_item"
    __table_args__ = (
        UniqueConstraint("board_id", "instrument_id", name="uq_watchlist_item"),
        Index("ix_watchlist_item_board_order", "board_id", "sort_order"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    board_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("watchlist_board.id", ondelete="CASCADE"),
        nullable=False,
    )
    instrument_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("instrument.id", ondelete="CASCADE"),
        nullable=False,
    )
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.current_timestamp(),
    )


class StockScreenerPreset(Base):
    """实例内共享的选股条件方案，不保存查询结果。"""

    __tablename__ = "stock_screener_preset"
    __table_args__ = (UniqueConstraint("name", name="uq_stock_screener_preset_name"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    filters: Mapped[dict[str, str | int | None]] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.current_timestamp())
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, nullable=False, server_default=func.current_timestamp(), onupdate=func.current_timestamp(),
    )


class StockScreenerRun(Base):
    """一个方案一期的成功结果；失败和运行元数据不入表。"""

    __tablename__ = "stock_screener_run"
    __table_args__ = (UniqueConstraint("preset_id", "frequency", "version_date", name="uq_stock_screener_run_version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    preset_id: Mapped[int] = mapped_column(ForeignKey("stock_screener_preset.id", ondelete="RESTRICT"), nullable=False)
    frequency: Mapped[str] = mapped_column(String(16), nullable=False)
    version_date: Mapped[date] = mapped_column(Date, nullable=False)
    results: Mapped[list[dict]] = mapped_column(JSON, nullable=False)


class ClStateSnapshot(Base):
    """缠论状态快照宽表。"""

    __tablename__ = "cl_state_snapshot"
    __table_args__ = (
        UniqueConstraint("instrument_id", "frequency", "scope", name="uq_cl_state_snapshot_identity"),
        Index("ix_cl_state_snapshot_filter", "frequency", "scope", "relative_pivot_position"),
        CheckConstraint("relative_pivot_position IN (0, 1, 2, 3)", name="ck_cl_state_snapshot_position"),
        CheckConstraint(
            "relative_previous_pivot_position IN (0, 1, 2, 3)",
            name="ck_cl_state_snapshot_previous_position",
        ),
        CheckConstraint(
            "last_structure_right_type IN (0, 1, 2)",
            name="ck_cl_state_snapshot_right_structure",
        ),
        CheckConstraint(
            "second_point_type IN (0, 1, 2)",
            name="ck_cl_state_snapshot_second_point",
        ),
        CheckConstraint(
            "quasi_second_point_type IN (0, 1, 2)",
            name="ck_cl_state_snapshot_quasi_second_point",
        ),
        CheckConstraint(
            "third_point_type IN (0, 1, 2)",
            name="ck_cl_state_snapshot_third_point",
        ),
        CheckConstraint(
            "quasi_third_point_type IN (0, 1, 2)",
            name="ck_cl_state_snapshot_quasi_third_point",
        ),
        CheckConstraint(
            "second_third_combined_type IN (0, 1, 2)",
            name="ck_cl_state_snapshot_second_third_combined",
        ),
        CheckConstraint("macd_water_state IN (0, 1, 2)", name="ck_cl_state_snapshot_macd_water"),
        {"comment": "缠论笔/线段状态快照宽表，每个标的、周期、构件一行"},
    )

    id: Mapped[int] = mapped_column(
        Integer,
        primary_key=True,
        autoincrement=True,
        comment="快照行主键",
    )
    instrument_id: Mapped[int] = mapped_column(
        Integer,
        ForeignKey("instrument.id", ondelete="CASCADE"),
        nullable=False,
        comment="关联 instrument.id；标的删除时级联删除",
    )
    frequency: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        comment="K 线周期，如 1day、60min",
    )
    scope: Mapped[str] = mapped_column(
        String(16),
        nullable=False,
        comment="状态构件类型：bi=笔，xianduan=线段",
    )
    relative_pivot_position: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="相对当前趋势最后一个中枢的位置：0=无中枢，1=中枢内，2=中枢下，3=中枢上；NULL=未计算",
    )
    relative_previous_pivot_position: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="相对前一趋势最后一个扩展中枢的位置：0=无扩展中枢，1=中枢内，2=中枢下，3=中枢上；NULL=未计算",
    )
    last_structure_right_type: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="当前 scope 最后一个构件的右侧类型：NULL=无法判断，0=无分型（fake），1=底分型，2=顶分型",
    )
    second_point_type: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="最后一笔的二买/二卖类型：NULL=无法判断，0=都不是，1=二买，2=二卖",
    )
    quasi_second_point_type: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="最后一笔的类二买/类二卖类型：NULL=无法判断，0=都不是，1=类二买，2=类二卖",
    )
    third_point_type: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="最后一笔的三买/三卖类型：NULL=无法判断，0=都不是，1=三买，2=三卖",
    )
    quasi_third_point_type: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="最后一笔的类三买/类三卖类型：NULL=无法判断，0=都不是，1=类三买，2=类三卖",
    )
    second_third_combined_type: Mapped[int | None] = mapped_column(
        Integer,
        nullable=True,
        comment="最后一笔的二三合买/二三合卖类型：NULL=无法判断，0=都不是，1=二三合买，2=二三合卖",
    )
    tail_volume_type: Mapped[int | None] = mapped_column(
        Integer, CheckConstraint("tail_volume_type IN (0, 1, 2)", name="ck_cl_state_snapshot_tail_volume"),
        nullable=True, comment="末笔右侧分型三根合并K线的成交量变化：NULL=无法判断，0=都不是，1=放量，2=缩量",
    )
    divergence_type: Mapped[int | None] = mapped_column(
        Integer, CheckConstraint("divergence_type IN (0, 1, 2)", name="ck_cl_state_snapshot_divergence"),
        nullable=True, comment="背驰：NULL=无法判断，0=都不是，1=上涨趋势背驰，2=下跌趋势背驰",
    )
    macd_water_state: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="最后一笔价格极值至最新K线的持续MACD水位（下降从低点起，上升从高点起）：NULL=无法判断，0=都不是，1=MACD在水上，2=MACD在水下",
    )
    macd_cross_type: Mapped[int | None] = mapped_column(
        Integer, CheckConstraint("macd_cross_type IN (0, 1, 2)", name="ck_cl_state_snapshot_macd_cross"),
        nullable=True, comment="末笔极值以来最后一次DIFF/DEA交叉与笔方向匹配：NULL=无法判断，0=都不是，1=金叉，2=死叉",
    )
    macd_cross_rejection_type: Mapped[int | None] = mapped_column(
        Integer, CheckConstraint("macd_cross_rejection_type IN (0, 1, 2)", name="ck_cl_state_snapshot_macd_rejection"),
        nullable=True, comment="MACD拒绝交叉：NULL=无法判断，0=都不是，1=拒绝死叉，2=拒绝金叉",
    )
    calculated_at: Mapped[datetime] = mapped_column(
        DateTime,
        nullable=False,
        server_default=func.current_timestamp(),
        comment="快照写入时间",
    )
    instrument: Mapped[Instrument] = relationship(foreign_keys=[instrument_id])

    @property
    def relative_pivot_position_name(self) -> str | None:
        return {
            0: "none",
            1: "inside",
            2: "below",
            3: "above",
        }.get(self.relative_pivot_position)

    @property
    def relative_previous_pivot_position_name(self) -> str | None:
        return {
            0: "none",
            1: "inside",
            2: "below",
            3: "above",
        }.get(self.relative_previous_pivot_position)


# The source tables must exist before SQLite can install the version triggers.
screener_revision = revision_table(Base.metadata)
screener_revision.add_is_dependent_on(Instrument.__table__)
screener_revision.add_is_dependent_on(ClStateSnapshot.__table__)


class InstrumentClassification(Base):
    """One current classification per instrument; no history or timestamp fields."""

    __tablename__ = "instrument_classification"

    instrument_id: Mapped[int] = mapped_column(
        Integer, ForeignKey("instrument.id", ondelete="CASCADE"), primary_key=True,
    )
    sw_l1_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    sw_l1_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    sw_l2_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    sw_l2_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    sw_l3_code: Mapped[str | None] = mapped_column(String(16), nullable=True)
    sw_l3_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    concepts: Mapped[list[dict] | None] = mapped_column(JSON(none_as_null=True), nullable=True)
    regions: Mapped[list[dict] | None] = mapped_column(JSON(none_as_null=True), nullable=True)
