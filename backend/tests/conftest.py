import uuid
from collections.abc import Generator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pydantic import PostgresDsn
from sqlalchemy.engine import make_url
from sqlmodel import Session, create_engine, text

from app.core.config import settings
from tests.utils.user import authentication_token_from_email
from tests.utils.utils import get_superuser_token_headers

# Configure the isolated database before test collection imports the API engine.
_source_url = make_url(str(settings.DATABASE_URL))
_test_database = f"app_test_{uuid.uuid4().hex}"
_test_url = _source_url.set(database=_test_database)
settings.DATABASE_URL = PostgresDsn(_test_url.render_as_string(hide_password=False))


@pytest.fixture(scope="session", autouse=True)
def db() -> Generator[Session]:
    from app.core.db import engine, init_db

    admin_engine = create_engine(
        _source_url.set(database="postgres"), isolation_level="AUTOCOMMIT"
    )
    created = False
    try:
        with admin_engine.connect() as connection:
            # The identifier is generated internally, never taken from user input.
            connection.execute(text(f'CREATE DATABASE "{_test_database}"'))
            created = True
        command.upgrade(Config(str(Path(__file__).parents[1] / "alembic.ini")), "head")
        with Session(engine) as session:
            init_db(session)
            yield session
    finally:
        engine.dispose()
        if created:
            with admin_engine.connect() as connection:
                connection.execute(text(f'DROP DATABASE "{_test_database}"'))
        admin_engine.dispose()


@pytest.fixture(scope="module")
def client() -> Generator[TestClient]:
    # Backend-only checkouts may not include a built frontend.
    frontend_dir = Path(__file__).parents[1] / "app" / "frontend"
    created = not frontend_dir.exists()
    if created:
        frontend_dir.mkdir()
    try:
        from app.main import app

        with TestClient(app) as c:
            yield c
    finally:
        if created:
            frontend_dir.rmdir()


@pytest.fixture(scope="module")
def superuser_token_headers(client: TestClient) -> dict[str, str]:
    return get_superuser_token_headers(client)


@pytest.fixture(scope="module")
def normal_user_token_headers(client: TestClient, db: Session) -> dict[str, str]:
    return authentication_token_from_email(
        client=client, email=settings.EMAIL_TEST_USER, db=db
    )
