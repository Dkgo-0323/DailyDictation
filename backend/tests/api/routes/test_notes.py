import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.core.config import settings
from app.core.security import create_access_token
from app.models import Note
from tests.utils.user import create_random_user


@pytest.mark.parametrize("is_superuser", [False, True])
def test_read_notes(client: TestClient, db: Session, is_superuser: bool) -> None:
    owner = create_random_user(db)
    owner.is_superuser = is_superuser
    other = create_random_user(db)
    now = datetime.now(UTC)
    notes = [
        Note(owner_id=owner.id, title=str(i), created_at=now + timedelta(seconds=i))
        for i in range(23)
    ]
    # Insert out of chronological order to verify sorting before pagination.
    db.add_all(list(reversed(notes[::2])) + notes[1::2])
    db.add(Note(owner_id=other.id, title="Private", created_at=now + timedelta(days=1)))
    db.add(owner)
    db.commit()
    headers = {
        "Authorization": f"Bearer {create_access_token(owner.id, timedelta(minutes=5))}"
    }
    url = f"{settings.API_V1_STR}/notes/"
    expected = [str(note.id) for note in reversed(notes)]
    for params, expected_ids in (
        ({}, expected[:20]),
        ({"skip": 1, "limit": 2}, expected[1:3]),
        ({"skip": 20, "limit": 20}, expected[20:]),
        ({"skip": 23, "limit": 20}, []),
    ):
        response = client.get(url, headers=headers, params=params)
        assert response.status_code == 200
        content = response.json()
        assert content["count"] == 23
        assert [note["id"] for note in content["data"]] == expected_ids
        assert all(note["owner_id"] == str(owner.id) for note in content["data"])
        assert all("idempotency_key" not in note for note in content["data"])

    empty_owner = create_random_user(db)
    empty_headers = {
        "Authorization": f"Bearer {create_access_token(empty_owner.id, timedelta(minutes=5))}"
    }
    response = client.get(url, headers=empty_headers)
    assert response.status_code == 200
    assert response.json() == {"data": [], "count": 0}


def test_read_notes_unauthenticated(client: TestClient) -> None:
    response = client.get(f"{settings.API_V1_STR}/notes/")
    assert response.status_code == 401


@pytest.mark.parametrize("is_superuser", [False, True])
def test_read_note(client: TestClient, db: Session, is_superuser: bool) -> None:
    owner = create_random_user(db)
    owner.is_superuser = is_superuser
    other = create_random_user(db)
    note = Note(
        owner_id=owner.id,
        title="Dictation",
        content="Private practice notes",
        idempotency_key=uuid.uuid4(),
    )
    other_note = Note(owner_id=other.id, title="Other user's note")
    db.add_all([owner, note, other_note])
    db.commit()
    headers = {
        "Authorization": f"Bearer {create_access_token(owner.id, timedelta(minutes=5))}"
    }
    response = client.get(f"{settings.API_V1_STR}/notes/{note.id}", headers=headers)
    assert response.status_code == 200
    content = response.json()
    assert content["id"] == str(note.id)
    assert content["owner_id"] == str(owner.id)
    assert content["title"] == note.title
    assert content["content"] == note.content
    assert content["version"] == note.version
    assert content["created_at"] is not None
    assert content["updated_at"] is not None
    assert "idempotency_key" not in content

    for note_id in (uuid.uuid4(), other_note.id):
        response = client.get(f"{settings.API_V1_STR}/notes/{note_id}", headers=headers)
        assert response.status_code == 404
        assert response.json() == {"detail": "Note not found"}

    response = client.get(f"{settings.API_V1_STR}/notes/not-a-uuid", headers=headers)
    assert response.status_code == 422


def test_read_note_unauthenticated(client: TestClient) -> None:
    response = client.get(f"{settings.API_V1_STR}/notes/{uuid.uuid4()}")
    assert response.status_code == 401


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
