import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Header, HTTPException, Query, status
from sqlalchemy.exc import IntegrityError
from sqlmodel import col, func, select

from app.api.deps import CurrentUser, SessionDep
from app.models import Note, NoteCreate, NotePublic, NotesPublic

router = APIRouter(
    prefix="/notes",
    tags=["notes"],
)


@router.get("/", response_model=NotesPublic)
def read_notes(
    session: SessionDep,
    current_user: CurrentUser,
    skip: Annotated[int, Query(ge=0)] = 0,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> NotesPublic:
    """Retrieve the current user's notes, including for superusers."""
    owner_filter = Note.owner_id == current_user.id
    count = session.exec(
        select(func.count()).select_from(Note).where(owner_filter)
    ).one()
    notes = session.exec(
        select(Note)
        .where(owner_filter)
        .order_by(
            col(Note.created_at).desc(),
            col(Note.id).desc(),
        )
        .offset(skip)
        .limit(limit)
    ).all()
    return NotesPublic(
        data=[NotePublic.model_validate(note) for note in notes], count=count
    )


@router.get("/{note_id}", response_model=NotePublic)
def read_note(
    note_id: uuid.UUID,
    session: SessionDep,
    current_user: CurrentUser,
) -> Note:
    """Retrieve a note owned by the current user."""
    note = session.exec(
        select(Note).where(Note.id == note_id, Note.owner_id == current_user.id)
    ).first()
    if note is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Note not found"
        )
    return note


@router.post(
    "/",
    response_model=NotePublic,
    status_code=status.HTTP_201_CREATED,
)
def create_note(
    *,
    session: SessionDep,
    current_user: CurrentUser,
    note_in: NoteCreate,
    idempotency_key: Annotated[uuid.UUID | None, Header()] = None,
) -> Any:
    """Create a note, or return the note previously created with this key."""
    owner_id = current_user.id
    statement = select(Note).where(
        Note.owner_id == owner_id,
        Note.idempotency_key == idempotency_key,
    )
    if idempotency_key is not None:
        existing_note = session.exec(statement).first()
        if existing_note is not None:
            return existing_note

    note = Note.model_validate(
        note_in,
        update={"owner_id": owner_id, "idempotency_key": idempotency_key},
    )
    session.add(note)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        # A concurrent request may have committed the same user's key first.
        if idempotency_key is not None:
            existing_note = session.exec(statement).first()
            if existing_note is not None:
                return existing_note
        raise
    session.refresh(note)
    return note
