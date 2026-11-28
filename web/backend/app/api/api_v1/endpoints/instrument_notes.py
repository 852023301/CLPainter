"""Append and read shared notes; no update or delete operations are exposed."""

from datetime import datetime, timezone
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query, Response, status
from pydantic import BaseModel, ConfigDict, StringConstraints, UUID4
from sqlalchemy import select, tuple_
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session, aliased

from ....db.base import engine
from ....db.models import Instrument, InstrumentNote

router = APIRouter(prefix="/instruments", tags=["instrument notes"])
PAGE_SIZE = 20
MAX_SQLITE_ID = 2**63 - 1


class NoteCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    content: Annotated[str, StringConstraints(strict=True, strip_whitespace=True, min_length=1, max_length=2000)]
    request_id: UUID4


class NoteOut(BaseModel):
    id: int
    instrument_id: int
    content: str
    created_at: datetime


class NotePage(BaseModel):
    items: list[NoteOut]
    next_before_id: int | None


def _public(note: InstrumentNote, instrument_id: int) -> NoteOut:
    # SQLite CURRENT_TIMESTAMP is UTC, but its DateTime column is timezone-naive.
    return NoteOut(
        id=note.id,
        instrument_id=instrument_id,
        content=note.content,
        created_at=note.created_at.replace(tzinfo=timezone.utc),
    )


def _owner(session: Session, instrument_id: int, expected_identity: str | None) -> dict[str, str]:
    row = (
        session.execute(
            select(Instrument.market, Instrument.asset_class, Instrument.code).where(Instrument.id == instrument_id)
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise HTTPException(404, "标的不存在")
    if expected_identity is not None and expected_identity != f"{row['market']}:{row['asset_class']}:{row['code']}":
        raise HTTPException(409, "标的登记信息已变化，请刷新页面后再试")
    return dict(row)


@router.get("/{instrument_id}/notes", response_model=NotePage)
def list_notes(
    response: Response,
    instrument_id: int = Path(..., gt=0, le=MAX_SQLITE_ID),
    before_id: int | None = Query(None, gt=0, le=MAX_SQLITE_ID),
    expected_identity: str | None = Query(None, max_length=96),
) -> NotePage:
    response.headers["Cache-Control"] = "no-store"
    with Session(engine) as session:
        owner = _owner(session, instrument_id, expected_identity)
        stmt = select(InstrumentNote).filter_by(**owner)
        if before_id is not None:
            anchor = aliased(InstrumentNote)
            boundary = (
                select(anchor.created_at, anchor.id).filter_by(**owner).where(anchor.id == before_id).scalar_subquery()
            )
            stmt = stmt.where(tuple_(InstrumentNote.created_at, InstrumentNote.id) < boundary)
        rows = session.scalars(
            stmt.order_by(InstrumentNote.created_at.desc(), InstrumentNote.id.desc()).limit(PAGE_SIZE + 1)
        ).all()
        return NotePage(
            items=[_public(row, instrument_id) for row in rows[:PAGE_SIZE]],
            next_before_id=rows[PAGE_SIZE - 1].id if len(rows) > PAGE_SIZE else None,
        )


@router.post(
    "/{instrument_id}/notes",
    response_model=NoteOut,
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {"model": NoteOut, "description": "Already appended by this request"},
        409: {"description": "Request ID already used for different content"},
    },
)
def append_note(
    payload: NoteCreate,
    response: Response,
    instrument_id: int = Path(..., gt=0, le=MAX_SQLITE_ID),
    expected_identity: str | None = Query(None, max_length=96),
) -> NoteOut:
    response.headers["Cache-Control"] = "no-store"
    key = str(payload.request_id)
    with Session(engine) as session, session.begin():
        owner = _owner(session, instrument_id, expected_identity)
        result = session.execute(
            insert(InstrumentNote)
            .values(**owner, request_id=key, content=payload.content)
            .on_conflict_do_nothing(index_elements=["market", "asset_class", "code", "request_id"])
        )
        note = session.scalars(select(InstrumentNote).filter_by(**owner, request_id=key)).one()
        if note.content != payload.content:
            raise HTTPException(409, "此请求标识已用于另一条备注")
        if result.rowcount == 0:
            response.status_code = status.HTTP_200_OK
        return _public(note, instrument_id)
