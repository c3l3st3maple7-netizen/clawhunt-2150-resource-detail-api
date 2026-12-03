"""FastAPI app for GET /api/mini/resources/{id} (S3-MINI-031).

Runs against SQLAlchemy 2 (PostgreSQL 16 in production, SQLite in fast tests).
Only fictional fixtures are used anywhere in this repository.
"""

from __future__ import annotations

import contextlib
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime, timezone

from fastapi import BackgroundTasks, Depends, FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from .config import Settings, get_settings
from .db import build_engine, build_session_factory
from .models import ConnectRequest, Member, Resource, new_id
from .schemas import ConnectRequestCreated, ResourceDetailOut
from .security import ImageSigner, hash_token, normalize_device_id
from .service import (
    ResourceNotFound,
    build_detail,
    is_live,
    is_own,
    load_visible_resource,
    resolve_connect_state,
)
from .views import RedisViewDeduper, SqlViewDeduper, ViewDeduper, actor_key


@dataclass
class PocState:
    settings: Settings
    sessions: sessionmaker[Session]
    signer: ImageSigner
    deduper: ViewDeduper


def current_time() -> datetime:
    """Overridable clock (tests freeze it to walk day boundaries)."""
    return datetime.now(timezone.utc)


def get_state(request: Request) -> PocState:
    state: PocState = request.app.state.poc
    return state


def get_session(request: Request) -> Iterator[Session]:
    state = get_state(request)
    session = state.sessions()
    try:
        yield session
    finally:
        session.close()


def get_device_id(
    x_device_id: str | None = Header(default=None, alias="X-Device-Id"),
) -> str | None:
    """Guest dedupe key; malformed/absent identifiers are ignored, never guessed."""
    return normalize_device_id(x_device_id)


def get_member(
    request: Request,
    session: Session = Depends(get_session),
    x_member_token: str | None = Header(default=None, alias="X-Member-Token"),
) -> Member | None:
    """Resolve the bearer token to an active member; unknown tokens act as guests."""
    if not x_member_token or len(x_member_token) > 256:
        return None
    token_hash = hash_token(x_member_token, get_state(request).settings.token_pepper)
    member = session.scalar(
        select(Member).where(
            Member.token_hash == token_hash,
            Member.is_active.is_(True),
            Member.deleted_at.is_(None),
        )
    )
    return member


def get_site_id(
    request: Request,
    member: Member | None = Depends(get_member),
    x_site_id: str | None = Header(default=None, alias="X-Site-Id"),
) -> str:
    """The member's own site is authoritative; a header can only pick a site for
    guests, and a header that contradicts the member's site is caught later
    (404) so it can never widen access."""
    header = (x_site_id or "").strip()
    if member is not None:
        return header or member.site_id
    return header or get_state(request).settings.default_site_id


def not_found() -> HTTPException:
    return HTTPException(status_code=404, detail="RESOURCE_NOT_FOUND")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    app = FastAPI(
        title="mini-resource-detail",
        version="1.0.0",
        description="Member-space resource detail endpoint (fictional data only).",
    )
    engine = build_engine(settings.database_url)
    sessions = build_session_factory(engine)
    signer = ImageSigner(
        settings.image_signing_secret,
        settings.image_url_base,
        ttl_seconds=settings.image_ttl_seconds,
    )
    redis_client = None
    if settings.redis_url:
        from redis import Redis  # local import: Redis is optional for SQL tests

        redis_client = Redis.from_url(settings.redis_url, decode_responses=True)
        deduper: ViewDeduper = RedisViewDeduper(redis_client, sessions, settings.tz)
    else:
        deduper = SqlViewDeduper(sessions, settings.tz)
    app.state.poc = PocState(settings=settings, sessions=sessions, signer=signer, deduper=deduper)
    app.state.engine = engine
    app.state.redis = redis_client

    def count_view(deduper_: ViewDeduper, resource_id: str, actor: str | None, now: datetime) -> None:
        # Runs after the response is sent; failures must not surface to the viewer.
        with contextlib.suppress(Exception):  # a counter must never fail a view
            deduper_.bump(resource_id, actor, now)

    @app.exception_handler(ResourceNotFound)
    def _resource_not_found(_: Request, __: ResourceNotFound) -> JSONResponse:
        return JSONResponse(status_code=404, content={"detail": "RESOURCE_NOT_FOUND"})

    @app.get("/healthz", include_in_schema=False)
    def healthz() -> dict[str, str]:
        return {"status": "ok"}

    @app.get(
        "/api/mini/resources/{resource_id}",
        response_model=ResourceDetailOut,
        response_model_exclude_none=False,
        responses={404: {"description": "RESOURCE_NOT_FOUND (deleted, other site, or not visible yet)"}},
    )
    def resource_detail(
        resource_id: str,
        response: Response,
        background: BackgroundTasks,
        session: Session = Depends(get_session),
        member: Member | None = Depends(get_member),
        device_id: str | None = Depends(get_device_id),
        site_id: str = Depends(get_site_id),
        now: datetime = Depends(current_time),
        state: PocState = Depends(get_state),
    ) -> ResourceDetailOut:
        resource = load_visible_resource(
            session, resource_id, member=member, site_id=site_id, now=now
        )
        detail = build_detail(
            session,
            resource,
            member=member,
            now=now,
            signer=state.signer,
            image_limit=state.settings.image_limit,
        )
        # The body is viewer-specific (connect_state, status); a shared cache must
        # never hand one member's document to another.
        response.headers["Cache-Control"] = "private, no-store"
        response.headers["Vary"] = "X-Member-Token, X-Device-Id, X-Site-Id"
        background.add_task(
            count_view,
            state.deduper,
            resource.id,
            actor_key(member.id if member else None, device_id),
            now,
        )
        return detail

    if settings.demo_routes:
        _register_demo_routes(app, not_found)

    return app


def _register_demo_routes(app: FastAPI, not_found) -> None:
    """Out-of-contract helpers for the PoC and its tests (DEMO_ROUTES=1 only).

    The ticket under test is a read endpoint; the connect-request creator exists so
    the `requested` state can be reached end-to-end, and the raw counter reader is
    only used by tests. Neither is exposed by a production deployment.
    """

    @app.post(
        "/api/mini/resources/{resource_id}/connect-requests",
        response_model=ConnectRequestCreated,
        status_code=201,
    )
    def create_connect_request(
        resource_id: str,
        response: Response,
        session: Session = Depends(get_session),
        member: Member | None = Depends(get_member),
        site_id: str = Depends(get_site_id),
        now: datetime = Depends(current_time),
    ) -> ConnectRequestCreated:
        """Helper used by clients and the tests to reach the `requested` state."""
        if member is None:
            raise HTTPException(status_code=401, detail="AUTH_REQUIRED")
        try:
            resource = load_visible_resource(
                session, resource_id, member=member, site_id=site_id, now=now
            )
        except ResourceNotFound:
            raise not_found() from None
        if is_own(member, resource):
            raise HTTPException(status_code=422, detail="OWN_RESOURCE")
        state, existing_id = resolve_connect_state(
            session, resource, member=member, now=now
        )
        if state == "requested" and existing_id:
            existing = session.get(ConnectRequest, existing_id)
            response.status_code = 200
            return ConnectRequestCreated(
                id=existing_id, status=existing.status if existing else "submitted"
            )
        if state == "closed" or not is_live(resource, now):
            raise HTTPException(status_code=409, detail="RESOURCE_CLOSED")
        request = ConnectRequest(
            id=new_id(),
            org_id=member.org_id,
            site_id=member.site_id,
            resource_id=resource.id,
            member_id=member.id,
            status="submitted",
            created_by=member.id,
        )
        session.add(request)
        session.commit()
        return ConnectRequestCreated(id=request.id, status=request.status)

    @app.get(
        "/api/mini/resources/{resource_id}/view-count",
        include_in_schema=False,
    )
    def view_count(
        resource_id: str,
        session: Session = Depends(get_session),
    ) -> dict[str, int]:
        resource = session.get(Resource, resource_id)
        if resource is None:
            raise not_found()
        return {"view_count": int(resource.view_count)}


app = create_app()
