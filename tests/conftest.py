from __future__ import annotations

import os
from datetime import datetime, timezone

import pytest
from app.config import Settings
from app.main import create_app, current_time
from app.models import Base
from app.seed import seed
from fastapi.testclient import TestClient

# 2026-12-03 14:00 Asia/Shanghai
FROZEN_NOW = datetime(2026, 12, 3, 6, 0, tzinfo=timezone.utc)


@pytest.fixture()
def clock() -> dict[str, datetime]:
    return {"now": FROZEN_NOW}


LIVE_DATABASE_URL = os.environ.get("APP_TEST_DATABASE_URL") or None


@pytest.fixture()
def app(tmp_path, clock):
    settings = Settings(
        database_url=LIVE_DATABASE_URL or f"sqlite:///{tmp_path / 'poc.db'}",
        image_signing_secret="unit-test-signing-secret",
        image_url_base="https://img.example.invalid",
        app_tz_name="Asia/Shanghai",
        default_site_id="site-main",
        demo_routes=True,
    )
    application = create_app(settings)
    engine = application.state.engine
    if LIVE_DATABASE_URL:
        # Live PostgreSQL run: the schema comes from Alembic; empty it per test.
        with engine.begin() as connection:
            for table in reversed(Base.metadata.sorted_tables):
                connection.execute(table.delete())
    else:
        Base.metadata.create_all(engine)
    session = application.state.poc.sessions()
    try:
        seed(session, FROZEN_NOW)
    finally:
        session.close()
    application.dependency_overrides[current_time] = lambda: clock["now"]
    yield application
    application.state.engine.dispose()


@pytest.fixture()
def client(app) -> TestClient:
    return TestClient(app)


@pytest.fixture()
def sessions(app):
    return app.state.poc.sessions


def detail(client: TestClient, resource_id: str, token: str | None = None, device: str = "device-1", site: str | None = None):
    headers = {"X-Device-Id": device}
    if token:
        headers["X-Member-Token"] = token
    if site:
        headers["X-Site-Id"] = site
    return client.get(f"/api/mini/resources/{resource_id}", headers=headers)


def counts(client: TestClient, resource_id: str) -> int:
    """Read the stored counter through the app's own session factory."""
    from app.models import Resource

    sessions = client.app.state.poc.sessions  # type: ignore[attr-defined]
    session = sessions()
    try:
        resource = session.get(Resource, resource_id)
        assert resource is not None
        return int(resource.view_count)
    finally:
        session.close()
