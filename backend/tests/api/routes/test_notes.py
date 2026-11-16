import uuid

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.core.config import settings
from app.models import Note


def test_create_note(
    client: TestClient, normal_user_token_headers: dict[str, str], db: Session
) -> None:
    data = {"title": "Dictation", "content": "Today's practice notes"}
    response = client.post(
        f"{settings.API_V1_STR}/notes/",
        headers=normal_user_token_headers,
        json=data,
    )
    assert response.status_code == 201
    content = response.json()
    user = client.get(
        f"{settings.API_V1_STR}/users/me", headers=normal_user_token_headers
    ).json()
    assert content["title"] == data["title"]
    assert content["content"] == data["content"]
    assert content["owner_id"] == user["id"]
    assert content["version"] == 1
    assert content["created_at"] is not None
    assert content["updated_at"] is not None
    note = db.get(Note, uuid.UUID(content["id"]))
    assert note is not None
    assert note.title == data["title"]
    assert note.content == data["content"]
    assert str(note.owner_id) == user["id"]
    assert note.idempotency_key is None


def test_create_note_unauthenticated(client: TestClient, db: Session) -> None:
    key = uuid.uuid4()
    response = client.post(
        f"{settings.API_V1_STR}/notes/",
        headers={"Idempotency-Key": str(key)},
        json={"title": "Unauthorized note"},
    )
    assert response.status_code == 401
    assert response.json()["detail"] == "Not authenticated"
    assert db.exec(select(Note).where(Note.idempotency_key == key)).all() == []


def test_create_note_same_user_same_key(
    client: TestClient, normal_user_token_headers: dict[str, str], db: Session
) -> None:
    key = uuid.uuid4()
    headers = {**normal_user_token_headers, "Idempotency-Key": str(key)}
    first = client.post(
        f"{settings.API_V1_STR}/notes/",
        headers=headers,
        json={"title": "Original", "content": "Original content"},
    )
    retry = client.post(
        f"{settings.API_V1_STR}/notes/",
        headers=headers,
        json={"title": "Changed", "content": "Changed content"},
    )
    assert first.status_code == 201
    assert retry.status_code == 201
    assert retry.json() == first.json()
    notes = db.exec(select(Note).where(Note.idempotency_key == key)).all()
    assert len(notes) == 1
    assert str(notes[0].id) == first.json()["id"]
    assert notes[0].title == "Original"
    assert notes[0].content == "Original content"


def test_create_note_different_users_same_key(
    client: TestClient,
    normal_user_token_headers: dict[str, str],
    superuser_token_headers: dict[str, str],
    db: Session,
) -> None:
    key = uuid.uuid4()
    results = []
    for headers, title in (
        (normal_user_token_headers, "User note"),
        (superuser_token_headers, "Admin note"),
    ):
        request_headers = {**headers, "Idempotency-Key": str(key)}
        response = client.post(
            f"{settings.API_V1_STR}/notes/",
            headers=request_headers,
            json={"title": title},
        )
        assert response.status_code == 201
        content = response.json()
        user = client.get(f"{settings.API_V1_STR}/users/me", headers=headers).json()
        assert content["owner_id"] == user["id"]
        assert content["title"] == title
        retry = client.post(
            f"{settings.API_V1_STR}/notes/",
            headers=request_headers,
            json={"title": "Retry"},
        )
        assert retry.status_code == 201
        assert retry.json() == content
        results.append(content)
    assert results[0]["id"] != results[1]["id"]
    assert results[0]["owner_id"] != results[1]["owner_id"]
    notes = db.exec(select(Note).where(Note.idempotency_key == key)).all()
    assert {str(note.id) for note in notes} == {note["id"] for note in results}
