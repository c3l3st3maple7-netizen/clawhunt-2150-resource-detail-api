"""View dedupe: one count per actor x resource x natural day, then +1 asynchronously.

Two interchangeable backends:

* :class:`SqlViewDeduper` — a primary-key insert into ``resource_view_day``.
  The unique key makes the check-and-increment atomic under PostgreSQL: of two
  concurrent requests exactly one insert succeeds, the other gets a unique
  violation and does not increment.
* :class:`RedisViewDeduper` — ``SADD`` on ``resource-view:{day}:{resource}``
  (atomic, one set per natural day) with a TTL that ends just after local
  midnight, as the platform contract requires Redis for this counter.

Both backends only touch the ``view_count`` column with a relative UPDATE, so no
read-modify-write race exists on the counter itself.
"""

from __future__ import annotations

from datetime import datetime, time, timedelta, timezone
from typing import Protocol
from zoneinfo import ZoneInfo

from redis import Redis
from sqlalchemy import insert, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from .models import Resource, ResourceViewDay
from .service import local_day

REDIS_KEY_PREFIX = "resource-view"


class ViewDeduper(Protocol):
    def bump(self, resource_id: str, actor_key: str | None, now: datetime) -> bool:
        """Count this view once per actor/day. Returns True when it counted."""


def increment_view_count(sessions: sessionmaker[Session], resource_id: str) -> None:
    session = sessions()
    try:
        with session.begin():
            session.execute(
                update(Resource)
                .where(Resource.id == resource_id)
                .values(view_count=Resource.view_count + 1)
            )
    finally:
        session.close()


class SqlViewDeduper:
    def __init__(self, sessions: sessionmaker[Session], tz: ZoneInfo) -> None:
        self._sessions = sessions
        self._tz = tz

    def bump(self, resource_id: str, actor_key: str | None, now: datetime) -> bool:
        if actor_key is None:
            return False
        day = local_day(now, self._tz)
        session = self._sessions()
        try:
            with session.begin():
                session.execute(
                    insert(ResourceViewDay).values(
                        resource_id=resource_id, actor_key=actor_key, view_day=day
                    )
                )
                session.execute(
                    update(Resource)
                    .where(Resource.id == resource_id)
                    .values(view_count=Resource.view_count + 1)
                )
            return True
        except IntegrityError:
            session.rollback()
            return False
        finally:
            session.close()


class RedisViewDeduper:
    def __init__(
        self,
        client: Redis,
        sessions: sessionmaker[Session],
        tz: ZoneInfo,
    ) -> None:
        self._redis = client
        self._sessions = sessions
        self._tz = tz

    def bump(self, resource_id: str, actor_key: str | None, now: datetime) -> bool:
        if actor_key is None:
            return False
        day = local_day(now, self._tz)
        key = f"{REDIS_KEY_PREFIX}:{day.isoformat()}:{resource_id}"
        # MULTI/EXEC so a key can never be written without its TTL.
        pipe = self._redis.pipeline(transaction=True)
        pipe.sadd(key, actor_key)
        pipe.expire(key, self._ttl_seconds(now))
        added, _ = pipe.execute()
        if int(added) != 1:
            return False
        increment_view_count(self._sessions, resource_id)
        return True

    def _ttl_seconds(self, now: datetime) -> int:
        local_now = now.astimezone(self._tz)
        tomorrow = local_now.date() + timedelta(days=1)
        midnight = datetime.combine(tomorrow, time.min, tzinfo=self._tz)
        return int((midnight - local_now).total_seconds()) + 120


def actor_key(member_id: str | None, device_id: str | None) -> str | None:
    if member_id:
        return f"member:{member_id}"
    if device_id:
        return f"device:{device_id}"
    # A guest with no device identifier cannot be deduplicated; counting it would
    # inflate the number on every refresh (and counting by IP would merge users).
    return None


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
