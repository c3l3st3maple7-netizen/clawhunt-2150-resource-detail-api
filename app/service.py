"""Read-side rules for GET /api/mini/resources/{id}.

Pure functions over a Session so the rules are testable without HTTP and so the
same visibility gate can be reused by the connect-request helper.
"""

from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from .models import (
    ACTIVE_CONNECT_STATUSES,
    CLOSED_RESOURCE_STATUSES,
    ConnectRequest,
    Member,
    Organization,
    Resource,
)
from .schemas import ConnectState, PublisherOut, ResourceDetailOut, ViewerStateOut
from .security import ImageSigner, is_safe_object_key


class ResourceNotFound(Exception):
    """Also used for rows the viewer may not see: never disclose which reason."""


def ensure_utc(value: datetime | None) -> datetime | None:
    """SQLite drops tzinfo; the platform stores UTC, so re-attach it."""
    if value is None:
        return None
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def local_day(now: datetime, tz: ZoneInfo) -> date:
    """Natural day in the client-facing timezone (Asia/Shanghai by default)."""
    return now.astimezone(tz).date()


def is_expired(resource: Resource, now: datetime) -> bool:
    expire_at = ensure_utc(resource.expire_at)
    return expire_at is not None and expire_at <= now


def is_live(resource: Resource, now: datetime) -> bool:
    return resource.status == "published" and not is_expired(resource, now)


def is_own(member: Member | None, resource: Resource) -> bool:
    return (
        member is not None
        and member.org_id == resource.org_id
        and member.site_id == resource.site_id
    )


def load_visible_resource(
    session: Session,
    resource_id: str,
    *,
    member: Member | None,
    site_id: str,
    now: datetime,
) -> Resource:
    resource = session.scalar(
        select(Resource)
        .options(joinedload(Resource.publisher), joinedload(Resource.images))
        .where(Resource.id == resource_id)
        .execution_options(populate_existing=True)
    )
    if resource is None or resource.deleted_at is not None:
        raise ResourceNotFound(resource_id)
    # A member is bound to one site; a mismatched site header is not a way around it.
    if member is not None and member.site_id != site_id:
        raise ResourceNotFound(resource_id)
    # Site isolation: another space never learns this row exists.
    if resource.site_id != site_id:
        raise ResourceNotFound(resource_id)
    if not is_own(member, resource) and not is_live(resource, now):
        # pending_review / draft / offline / rejected / expired are invisible.
        raise ResourceNotFound(resource_id)
    return resource


def latest_active_request(
    session: Session, member_id: str, resource_id: str
) -> ConnectRequest | None:
    return session.scalar(
        select(ConnectRequest)
        .where(
            ConnectRequest.member_id == member_id,
            ConnectRequest.resource_id == resource_id,
            ConnectRequest.status.in_(ACTIVE_CONNECT_STATUSES),
            ConnectRequest.deleted_at.is_(None),
        )
        .order_by(ConnectRequest.created_at.desc(), ConnectRequest.id.desc())
        .limit(1)
    )


def resolve_connect_state(
    session: Session,
    resource: Resource,
    *,
    member: Member | None,
    now: datetime,
) -> tuple[ConnectState, str | None]:
    """Precedence: closed (offline/rejected/expired) > own_resource > need_auth
    > requested > can_connect.

    ``closed`` is evaluated first so the value is reachable at all: rows that are
    not live are 404 for everyone outside the publishing enterprise, so only the
    owning enterprise ever receives the detail document for them.
    """
    if resource.status in CLOSED_RESOURCE_STATUSES or is_expired(resource, now):
        return "closed", None
    if is_own(member, resource):
        return "own_resource", None
    if member is None:
        return "need_auth", None
    active = latest_active_request(session, member.id, resource.id)
    if active is not None:
        return "requested", active.id
    return "can_connect", None


def count_active_connect_requests(session: Session, resource_id: str) -> int:
    return int(
        session.scalar(
            select(func.count(ConnectRequest.id)).where(
                ConnectRequest.resource_id == resource_id,
                ConnectRequest.status.in_(ACTIVE_CONNECT_STATUSES),
                ConnectRequest.deleted_at.is_(None),
            )
        )
        or 0
    )


def count_published_resources(
    session: Session, *, org_id: str, site_id: str, now: datetime
) -> int:
    return int(
        session.scalar(
            select(func.count(Resource.id)).where(
                Resource.org_id == org_id,
                Resource.site_id == site_id,
                Resource.status == "published",
                Resource.deleted_at.is_(None),
                (Resource.expire_at.is_(None)) | (Resource.expire_at > now),
            )
        )
        or 0
    )


MAX_IMAGES = 6


def visible_image_keys(resource: Resource, limit: int = MAX_IMAGES) -> list[str]:
    """Deterministic order, no nulls, no duplicates, unsafe keys dropped."""
    limit = max(0, min(limit, MAX_IMAGES))
    if limit == 0:
        return []
    seen: set[str] = set()
    keys: list[str] = []
    for image in sorted(resource.images, key=lambda i: (i.sort_order, i.object_key)):
        if getattr(image, "deleted_at", None) is not None:
            continue
        key = (image.object_key or "").strip()
        if not is_safe_object_key(key) or key in seen:
            continue
        seen.add(key)
        keys.append(key)
        if len(keys) >= limit:
            break
    return keys


def safe_logo_url(value: str | None) -> str:
    """Only http(s) assets are echoed; anything else is blanked."""
    candidate = (value or "").strip()
    if candidate.startswith("https://") or candidate.startswith("http://"):
        return candidate
    return ""


def _as_str_list(value: object) -> list[str]:
    if not isinstance(value, (list, tuple)):
        return []
    return [str(item) for item in value if isinstance(item, (str, int, float))]


def build_publisher(
    session: Session, publisher: Organization, *, site_id: str, now: datetime
) -> PublisherOut:
    return PublisherOut(
        id=publisher.id,
        short_name=publisher.short_name,
        logo_url=safe_logo_url(publisher.logo_url),
        industry_tags=_as_str_list(publisher.industry_tags),
        street_name=publisher.street_name,
        verified=bool(publisher.verified),
        resource_count=count_published_resources(
            session, org_id=publisher.id, site_id=site_id, now=now
        ),
    )


def build_detail(
    session: Session,
    resource: Resource,
    *,
    member: Member | None,
    now: datetime,
    signer: ImageSigner,
    image_limit: int = 6,
) -> ResourceDetailOut:
    own = is_own(member, resource)
    state, request_id = resolve_connect_state(
        session, resource, member=member, now=now
    )
    keys = visible_image_keys(resource, limit=image_limit)
    return ResourceDetailOut(
        id=resource.id,
        type=resource.type,
        category=resource.category,
        title=resource.title,
        description=resource.description,
        tags=_as_str_list(resource.tags),
        images=[signer.sign(key, now=now) for key in keys],
        publisher=build_publisher(
            session, resource.publisher, site_id=resource.site_id, now=now
        ),
        view_count=int(resource.view_count),
        connect_count=count_active_connect_requests(session, resource.id),
        published_at=ensure_utc(resource.published_at),
        expire_at=ensure_utc(resource.expire_at),
        viewer_state=ViewerStateOut(connect_state=state, my_request_id=request_id),
        status=resource.status if own else None,
        reject_reason=resource.reject_reason if own else None,
    )
