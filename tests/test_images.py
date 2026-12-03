"""Images: at most 6, order preserved, 1-hour HMAC links, unsafe keys dropped."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from app.schemas import ResourceDetailOut
from app.security import ImageSigner, is_safe_object_key
from app.seed import CANARY_PHONE
from app.service import visible_image_keys
from pydantic import ValidationError
from tests.conftest import detail

NOW = datetime(2026, 12, 3, 6, 0, tzinfo=timezone.utc)
SIGNER = ImageSigner("unit-test-signing-secret", "https://img.example.invalid")


def parse(url: str) -> tuple[str, int, str]:
    parsed = urlparse(url)
    query = parse_qs(parsed.query)
    return parsed.path.lstrip("/"), int(query["expires"][0]), query["sig"][0]


def test_images_are_capped_at_six_in_stored_order(client):
    body = detail(client, "res-published", token="token-beta").json()
    keys = [parse(url)[0] for url in body["images"]]
    assert keys == [
        "alpha/res-published/0.jpg",
        "alpha/res-published/1.jpg",
        "alpha/res-published/2.jpg",
        "alpha/res-published/3.jpg",
        "alpha/res-published/4.jpg",
        "alpha/res-published/5.jpg",
    ]


def test_links_expire_in_one_hour_and_verify(client):
    body = detail(client, "res-published", token="token-beta").json()
    for url in body["images"]:
        key, expires, signature = parse(url)
        assert abs(expires - int(NOW.timestamp()) - 3600) <= 5
        assert SIGNER.verify(key, expires, signature, now=NOW)
        assert not SIGNER.verify(key, expires, "0" * 64, now=NOW)


def test_expired_link_fails_verification():
    signed = SIGNER.sign("alpha/res-published/0.jpg", now=NOW)
    key, expires, signature = parse(signed)
    assert SIGNER.verify(key, expires, signature, now=NOW)
    assert not SIGNER.verify(
        key, expires, signature, now=NOW + timedelta(seconds=3601)
    )


def test_verification_without_an_explicit_clock_still_rejects_old_links():
    """Forgetting `now` must not turn an expired link into a valid one."""
    signed = SIGNER.sign("alpha/res-published/0.jpg", now=datetime.now(timezone.utc) - timedelta(hours=2))
    key, expires, signature = parse(signed)
    assert not SIGNER.verify(key, expires, signature)

    fresh = SIGNER.sign("alpha/res-published/0.jpg")
    key, expires, signature = parse(fresh)
    assert SIGNER.verify(key, expires, signature)


def test_a_different_secret_cannot_forge_a_link():
    other = ImageSigner("another-secret", "https://img.example.invalid")
    key, expires, signature = parse(SIGNER.sign("a/b.jpg", now=NOW))
    assert not other.verify(key, expires, signature, now=NOW)


def test_soft_deleted_image_is_not_signed(client, sessions):
    from app.models import ResourceImage
    from sqlalchemy import select

    session = sessions()
    try:
        image = session.scalar(
            select(ResourceImage).where(
                ResourceImage.object_key == "alpha/res-published/0.jpg"
            )
        )
        assert image is not None
        image.deleted_at = datetime(2026, 12, 3, 5, 0, tzinfo=timezone.utc)
        session.commit()
    finally:
        session.close()
    body = detail(client, "res-published", token="token-beta").json()
    keys = [parse(url)[0] for url in body["images"]]
    assert "alpha/res-published/0.jpg" not in keys
    assert len(keys) == 6  # the next usable key fills the freed slot


def test_unsafe_object_keys_never_appear(client):
    raw = detail(client, "res-published", token="token-beta").text
    assert ".." not in raw
    assert "escape.jpg" not in raw
    assert not is_safe_object_key("../escape.jpg")
    assert not is_safe_object_key("https://evil.example/x.jpg")
    assert not is_safe_object_key("a//b.jpg")
    assert not is_safe_object_key("")
    assert is_safe_object_key("alpha/res-published/0.jpg")


def test_image_limit_can_be_lowered_and_dedupes_and_skips_blanks():
    resource = SimpleNamespace(
        images=[
            SimpleNamespace(object_key="a/1.jpg", sort_order=1),
            SimpleNamespace(object_key="a/1.jpg", sort_order=0),
            SimpleNamespace(object_key="", sort_order=2),
            SimpleNamespace(object_key=None, sort_order=3),
            SimpleNamespace(object_key="a/2.jpg", sort_order=4),
        ]
    )
    assert visible_image_keys(resource, limit=6) == ["a/1.jpg", "a/2.jpg"]
    assert visible_image_keys(resource, limit=1) == ["a/1.jpg"]


def test_response_model_rejects_an_orm_object_and_unknown_fields():
    class FakeRow:
        id = "res-published"
        internal_note = "内部备注"

    with pytest.raises(ValidationError):
        ResourceDetailOut.model_validate(FakeRow())

    with pytest.raises(ValidationError):
        ResourceDetailOut(
            id="x",
            type="supply",
            category="场地",
            title="t",
            description="d",
            tags=[],
            images=[],
            publisher={
                "id": "p",
                "short_name": "s",
                "logo_url": "",
                "industry_tags": [],
                "street_name": "",
                "verified": True,
                "resource_count": 0,
            },
            view_count=0,
            connect_count=0,
            published_at=None,
            expire_at=None,
            viewer_state={"connect_state": "can_connect", "my_request_id": None},
            contact_phone=CANARY_PHONE,
        )


def test_every_image_url_is_https_and_signature_hex(client):
    body = detail(client, "res-published", token="token-beta").json()
    for url in body["images"]:
        assert url.startswith("https://img.example.invalid/")
        assert re.search(r"sig=[0-9a-f]{64}$", url)
