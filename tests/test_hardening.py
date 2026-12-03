"""Round-2 hardening tests: caps, coercion, storage hygiene, clock handling."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.security import ImageSigner, hash_token
from app.service import MAX_IMAGES, safe_logo_url, visible_image_keys
from fastapi.testclient import TestClient
from tests.conftest import detail


def test_image_limit_cannot_exceed_the_contract_cap():
    resource = SimpleNamespace(
        images=[SimpleNamespace(object_key=f"a/{i}.jpg", sort_order=i) for i in range(12)]
    )
    assert len(visible_image_keys(resource, limit=50)) == MAX_IMAGES
    assert len(visible_image_keys(resource, limit=0)) == 0


def test_logo_url_is_blanked_unless_http():
    assert safe_logo_url("https://img.example.invalid/a.png").startswith("https://")
    assert safe_logo_url("http://img.example.invalid/a.png").startswith("http://")
    assert safe_logo_url("javascript:alert(1)") == ""
    assert safe_logo_url(None) == ""
    assert safe_logo_url("  ") == ""


def test_description_keeps_full_text_and_newlines(client):
    body = detail(client, "res-published", token="token-beta").json()
    assert "\n第二段" in body["description"]
    assert body["description"].startswith("完整的虚构描述")


def test_timestamps_are_utc_aware(client):
    body = detail(client, "res-published", token="token-beta").json()
    published = datetime.fromisoformat(body["published_at"])
    expire = datetime.fromisoformat(body["expire_at"])
    assert published.utcoffset() == timedelta(0)
    assert expire.utcoffset() == timedelta(0)
    assert expire > published


def test_signer_accepts_a_naive_utc_datetime():
    signer = ImageSigner("secret", "https://img.example.invalid")
    url = signer.sign("a/b.jpg", now=datetime(2026, 12, 3, 6, 0))
    assert "expires=" in url


def test_database_stores_only_the_token_digest(app):
    from app.models import Member
    from sqlalchemy import select

    session = app.state.poc.sessions()
    try:
        stored = [m.token_hash for m in session.scalars(select(Member))]
    finally:
        session.close()
    assert "token-beta" not in stored
    assert hash_token("token-beta") in stored


def test_soft_deleted_member_is_treated_as_a_guest(client, sessions):
    from app.models import Member

    session = sessions()
    try:
        member = session.get(Member, "member-beta")
        assert member is not None
        member.deleted_at = datetime(2026, 12, 3, 5, 0, tzinfo=timezone.utc)
        session.commit()
    finally:
        session.close()
    body = detail(client, "res-published", token="token-beta").json()
    assert body["viewer_state"]["connect_state"] == "need_auth"
    assert body["status"] is None


def test_soft_deleted_connect_request_is_not_an_intent(client, sessions):
    from app.models import ConnectRequest

    session = sessions()
    try:
        request = session.get(ConnectRequest, "cr-beta-live")
        assert request is not None
        request.deleted_at = datetime(2026, 12, 3, 5, 0, tzinfo=timezone.utc)
        session.commit()
    finally:
        session.close()
    body = detail(client, "res-published", token="token-beta").json()
    assert body["connect_count"] == 0
    assert body["viewer_state"]["connect_state"] == "can_connect"


def test_unknown_and_oversized_identifiers_are_plain_404(client):
    assert detail(client, "x" * 500, token="token-beta").status_code == 404
    assert detail(client, "res-published", token="token-beta", site="x" * 500).status_code == 404


def test_404_never_creates_a_view_row(client, app):
    from app.models import ResourceViewDay
    from sqlalchemy import func, select

    detail(client, "res-pending", token="token-beta")
    session = app.state.poc.sessions()
    try:
        count = session.scalar(select(func.count()).select_from(ResourceViewDay))
    finally:
        session.close()
    assert count == 0


def test_response_is_not_cached_by_shared_proxies(client):
    """A viewer-specific body carries private/no-store and a Vary on its headers."""
    response = detail(client, "res-published", token="token-beta")
    assert response.headers["cache-control"] == "private, no-store"
    vary = response.headers["vary"]
    for header in ("X-Member-Token", "X-Device-Id", "X-Site-Id"):
        assert header in vary
    anon = detail(client, "res-published")
    assert anon.json()["viewer_state"]["connect_state"] == "need_auth"


def test_demo_routes_are_off_by_default(tmp_path):
    from app.config import Settings
    from app.main import create_app

    application = create_app(
        Settings(database_url=f"sqlite:///{tmp_path / 'demo.db'}", image_signing_secret="x")
    )
    assert set(application.openapi()["paths"]) == {"/api/mini/resources/{resource_id}"}
    with TestClient(application) as local:
        assert local.post("/api/mini/resources/res-published/connect-requests").status_code == 404
        assert local.get("/api/mini/resources/res-published/view-count").status_code == 404
    application.state.engine.dispose()


def test_production_refuses_the_sample_image_secret(monkeypatch):
    from app.config import Settings

    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.delenv("IMAGE_SIGNING_SECRET", raising=False)
    try:
        Settings.from_env()
    except RuntimeError as exc:
        assert "IMAGE_SIGNING_SECRET" in str(exc)
    else:  # pragma: no cover - the guard must fire
        raise AssertionError("production booted with the sample signing key")
    monkeypatch.setenv("IMAGE_SIGNING_SECRET", "a-real-production-key")
    assert Settings.from_env().image_signing_secret == "a-real-production-key"


def test_health_endpoint(client):
    assert client.get("/healthz").json() == {"status": "ok"}


def test_openapi_documents_the_whitelist(client):
    schema = client.get("/openapi.json").json()
    fields = set(schema["components"]["schemas"]["ResourceDetailOut"]["properties"])
    assert fields == {
        "id", "type", "category", "title", "description", "tags", "images", "publisher",
        "view_count", "connect_count", "published_at", "expire_at", "viewer_state",
        "status", "reject_reason",
    }
    assert schema["components"]["schemas"]["ViewerStateOut"]["properties"]["connect_state"]["enum"] == [
        "can_connect", "requested", "own_resource", "need_auth", "closed",
    ]


def test_utcnow_helper_is_timezone_aware():
    from app.views import utcnow

    assert utcnow().tzinfo == timezone.utc
