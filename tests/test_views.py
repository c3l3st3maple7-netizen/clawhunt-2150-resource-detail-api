"""AC3 plus the day-boundary, guest and concurrency rules of the view counter."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import pytest
from app.views import RedisViewDeduper, SqlViewDeduper, actor_key
from tests.conftest import counts, detail

SHANGHAI = ZoneInfo("Asia/Shanghai")


def test_first_response_is_built_before_the_async_increment(client):
    first = detail(client, "res-published", token="token-beta")
    assert first.json()["view_count"] == 0  # counted right after the response
    second = detail(client, "res-published", token="token-beta")
    assert second.json()["view_count"] == 1


def test_three_views_same_user_same_day_add_one(client):
    for _ in range(3):
        assert detail(client, "res-published", token="token-beta").status_code == 200
    assert counts(client, "res-published") == 1


def test_another_user_adds_one_and_the_same_user_next_day_adds_another(client, clock):
    detail(client, "res-published", token="token-beta")
    detail(client, "res-published", token="token-alpha2")
    assert counts(client, "res-published") == 2

    clock["now"] = clock["now"] + timedelta(days=1)
    detail(client, "res-published", token="token-beta")
    assert counts(client, "res-published") == 3


def test_guest_counts_by_device_id(client):
    for _ in range(3):
        detail(client, "res-published", device="device-9")
    assert counts(client, "res-published") == 1
    detail(client, "res-published", device="device-10")
    assert counts(client, "res-published") == 2


def test_guest_without_device_id_is_not_counted(client):
    for _ in range(3):
        client.get("/api/mini/resources/res-published")
    assert counts(client, "res-published") == 0


def test_malformed_device_id_is_not_counted(client):
    for raw in ("", "   ", "a" * 300, "bad id!", "../../etc"):
        client.get("/api/mini/resources/res-published", headers={"X-Device-Id": raw})
    assert counts(client, "res-published") == 0


def test_longest_allowed_device_id_fits_the_actor_key_column(client):
    """'device:' + a 128-char id must fit resource_view_day.actor_key (PostgreSQL)."""
    device = "d" * 128
    for _ in range(3):
        assert detail(client, "res-published", device=device).status_code == 200
    assert counts(client, "res-published") == 1


def test_invalid_member_token_falls_back_to_device_dedupe(client):
    for _ in range(2):
        body = detail(client, "res-published", token="not-a-token").json()
        assert body["viewer_state"]["connect_state"] == "need_auth"
    assert counts(client, "res-published") == 1


def test_member_token_beats_device_id(client):
    detail(client, "res-published", token="token-beta", device="device-1")
    detail(client, "res-published", token="token-beta", device="device-2")
    assert counts(client, "res-published") == 1


def test_natural_day_boundary_is_asia_shanghai_not_utc(client, clock):
    # 15:59:59Z = 2026-12-03 23:59:59 in Shanghai; 16:00:00Z = 2026-12-04 00:00
    clock["now"] = datetime(2026, 12, 3, 15, 59, 59, tzinfo=timezone.utc)
    detail(client, "res-published", token="token-beta")
    clock["now"] = datetime(2026, 12, 3, 16, 0, 1, tzinfo=timezone.utc)
    detail(client, "res-published", token="token-beta")
    assert counts(client, "res-published") == 2


def test_two_utc_days_inside_one_shanghai_day_count_once(client, clock):
    # 16:30Z Dec 2 and 15:30Z Dec 3 are both Dec 3 in Shanghai
    clock["now"] = datetime(2026, 12, 2, 16, 30, tzinfo=timezone.utc)
    detail(client, "res-published", token="token-beta")
    clock["now"] = datetime(2026, 12, 3, 15, 30, tzinfo=timezone.utc)
    detail(client, "res-published", token="token-beta")
    assert counts(client, "res-published") == 1


def test_hidden_rows_do_not_count_views(client):
    detail(client, "res-pending", token="token-beta")  # 404
    detail(client, "res-published", token="token-beta")
    assert counts(client, "res-published") == 1


def test_actor_key_never_uses_ip_or_empty_identity():
    assert actor_key("m1", "d1") == "member:m1"
    assert actor_key(None, "d1") == "device:d1"
    assert actor_key(None, None) is None


def test_sql_deduper_returns_false_on_a_duplicate_insert(sessions):
    deduper = SqlViewDeduper(sessions, SHANGHAI)
    now = datetime(2026, 12, 3, 6, 0, tzinfo=timezone.utc)
    assert deduper.bump("res-published", "member:member-beta", now) is True
    assert deduper.bump("res-published", "member:member-beta", now) is False


def test_redis_deduper_counts_once_and_sets_a_ttl(sessions):
    fakeredis = pytest.importorskip("fakeredis")
    client = fakeredis.FakeRedis(decode_responses=True)
    deduper = RedisViewDeduper(client, sessions, SHANGHAI)
    now = datetime(2026, 12, 3, 6, 0, tzinfo=timezone.utc)
    assert deduper.bump("res-published", "member:member-beta", now) is True
    assert deduper.bump("res-published", "member:member-beta", now) is False
    key = "resource-view:2026-12-03:res-published"
    assert client.smembers(key) == {"member:member-beta"}
    ttl = client.ttl(key)
    assert 0 < ttl <= 86400 + 120
    assert counts_via_sessions(sessions, "res-published") == 1


def test_redis_deduper_concurrent_bumps_count_once(sessions):
    fakeredis = pytest.importorskip("fakeredis")
    from concurrent.futures import ThreadPoolExecutor

    client = fakeredis.FakeRedis(decode_responses=True)
    deduper = RedisViewDeduper(client, sessions, SHANGHAI)
    now = datetime(2026, 12, 3, 6, 0, tzinfo=timezone.utc)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(
            pool.map(
                lambda _: deduper.bump("res-published", "device:race", now), range(16)
            )
        )
    assert results.count(True) >= 1
    assert counts_via_sessions(sessions, "res-published") == 1


def counts_via_sessions(sessions, resource_id: str) -> int:
    from app.models import Resource

    session = sessions()
    try:
        resource = session.get(Resource, resource_id)
        assert resource is not None
        return int(resource.view_count)
    finally:
        session.close()


@pytest.mark.skipif(
    not __import__("os").environ.get("APP_TEST_DATABASE_URL"),
    reason="needs a real PostgreSQL server (unique-constraint race)",
)
def test_sql_deduper_is_atomic_under_real_concurrency(sessions):
    """Eight simultaneous first views of one resource must count exactly once."""
    from concurrent.futures import ThreadPoolExecutor

    deduper = SqlViewDeduper(sessions, SHANGHAI)
    now = datetime(2026, 12, 3, 6, 0, tzinfo=timezone.utc)
    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(
            pool.map(lambda _: deduper.bump("res-published", "device:pg-race", now), range(8))
        )
    assert results.count(True) == 1
    assert counts_via_sessions(sessions, "res-published") == 1
