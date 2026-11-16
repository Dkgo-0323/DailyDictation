import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Header, status
from sqlalchemy.exc import IntegrityError
from sqlmodel import select

from app.api.deps import CurrentUser, SessionDep
from app.models import Note, NoteCreate, NotePublic

router = APIRouter(
    prefix="/notes",
    tags=["notes"],
)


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
