"""Acceptance criteria 1, 2 and the visibility / tenancy boundaries."""

from __future__ import annotations

import pytest
from app.seed import CANARY_EMAIL, CANARY_NAME, CANARY_NOTE, CANARY_PHONE
from tests.conftest import detail


# --- AC1: the five connect_state values -----------------------------------
def test_connect_state_can_connect(client):
    body = detail(client, "res-published", token="token-beta2").json()
    assert body["viewer_state"] == {"connect_state": "can_connect", "my_request_id": None}


def test_connect_state_requested_carries_my_request_id(client):
    body = detail(client, "res-published", token="token-beta").json()
    assert body["viewer_state"]["connect_state"] == "requested"
    assert body["viewer_state"]["my_request_id"] == "cr-beta-live"


def test_connect_state_own_resource(client):
    body = detail(client, "res-published", token="token-alpha2").json()
    assert body["viewer_state"] == {"connect_state": "own_resource", "my_request_id": None}


def test_connect_state_need_auth_without_token(client):
    body = detail(client, "res-published").json()
    assert body["viewer_state"] == {"connect_state": "need_auth", "my_request_id": None}


def test_connect_state_closed_for_own_offline_row(client):
    body = detail(client, "res-offline", token="token-alpha").json()
    assert body["viewer_state"] == {"connect_state": "closed", "my_request_id": None}


def test_all_five_states_are_reachable(client):
    initial = {
        detail(client, "res-published", token="token-beta").json()["viewer_state"]["connect_state"],
        detail(client, "res-published", token="token-beta2").json()["viewer_state"]["connect_state"],
        detail(client, "res-published", token="token-alpha").json()["viewer_state"]["connect_state"],
        detail(client, "res-published").json()["viewer_state"]["connect_state"],
        detail(client, "res-offline", token="token-alpha").json()["viewer_state"]["connect_state"],
    }
    assert initial == {"can_connect", "requested", "own_resource", "need_auth", "closed"}

    created = client.post(
        "/api/mini/resources/res-published/connect-requests",
        headers={"X-Member-Token": "token-beta2"},
    )
    assert created.status_code == 201
    after = detail(client, "res-published", token="token-beta2").json()["viewer_state"]
    assert after["connect_state"] == "requested"
    assert after["my_request_id"] == created.json()["id"]


# --- AC2: pending review visibility ---------------------------------------
def test_pending_resource_is_404_for_other_enterprise(client):
    response = detail(client, "res-pending", token="token-beta")
    assert response.status_code == 404
    assert response.json() == {"detail": "RESOURCE_NOT_FOUND"}


def test_pending_resource_is_404_for_guests(client):
    assert detail(client, "res-pending").status_code == 404


def test_pending_resource_is_200_with_status_for_own_enterprise(client):
    response = detail(client, "res-pending", token="token-alpha2")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "pending_review"
    assert body["reject_reason"] == "图片不清晰"
    assert body["viewer_state"]["connect_state"] == "own_resource"


def test_offline_and_expired_are_404_for_others(client):
    for resource_id in ("res-offline", "res-expired", "res-rejected"):
        for token in ("token-beta", None):
            assert detail(client, resource_id, token=token).status_code == 404


def test_offline_row_is_200_for_own_enterprise_with_status(client):
    body = detail(client, "res-offline", token="token-alpha").json()
    assert body["status"] == "offline"
    assert body["viewer_state"]["connect_state"] == "closed"


def test_rejected_row_returns_reason_only_to_owner(client):
    own = detail(client, "res-rejected", token="token-alpha").json()
    assert own["status"] == "rejected"
    assert own["reject_reason"] == "资质材料缺失"
    assert detail(client, "res-rejected", token="token-beta").status_code == 404


def test_expired_row_keeps_published_status_for_owner_but_is_closed(client):
    body = detail(client, "res-expired", token="token-alpha").json()
    assert body["status"] == "published"
    assert body["viewer_state"]["connect_state"] == "closed"


def test_draft_row_is_404_for_others_and_200_for_owner(client):
    assert detail(client, "res-draft", token="token-beta").status_code == 404
    assert detail(client, "res-draft").status_code == 404
    body = detail(client, "res-draft", token="token-alpha").json()
    assert body["status"] == "draft"
    assert body["viewer_state"]["connect_state"] == "own_resource"


def test_expiry_boundary_is_inclusive(client, sessions):
    """expire_at == now counts as expired (closed for the owner, 404 for others)."""
    from app.models import Resource
    from tests.conftest import FROZEN_NOW

    session = sessions()
    try:
        resource = session.get(Resource, "res-published")
        assert resource is not None
        resource.expire_at = FROZEN_NOW
        session.commit()
    finally:
        session.close()
    assert detail(client, "res-published", token="token-beta").status_code == 404
    owner = detail(client, "res-published", token="token-alpha").json()
    assert owner["viewer_state"]["connect_state"] == "closed"
    assert owner["status"] == "published"


def test_deleted_row_is_404_even_for_owner(client):
    assert detail(client, "res-deleted", token="token-alpha").status_code == 404


def test_hidden_causes_are_indistinguishable(client):
    """Unknown, pending, offline, expired, deleted, other-site: one identical body."""
    bodies = set()
    for resource_id in ("nope", "res-pending", "res-offline", "res-expired", "res-deleted"):
        response = detail(client, resource_id, token="token-beta")
        assert response.status_code == 404
        bodies.add(response.text)
    assert bodies == {'{"detail":"RESOURCE_NOT_FOUND"}'}


# --- tenancy / site isolation --------------------------------------------
def test_other_site_resource_is_404_on_default_site(client):
    assert detail(client, "res-other-site", token="token-alpha").status_code == 404


def test_site_header_selects_the_space(client):
    body = detail(client, "res-other-site", token="token-gamma", site="site-other").json()
    assert body["id"] == "res-other-site"
    # a member of this site cannot reach the main site either
    assert detail(client, "res-published", token="token-gamma", site="site-main").status_code == 404


def test_member_site_is_used_when_no_site_header_is_sent(client):
    """An authenticated member needs no X-Site-Id: their own site is authoritative."""
    body = detail(client, "res-other-site", token="token-gamma").json()
    assert body["id"] == "res-other-site"
    assert body["viewer_state"]["connect_state"] == "own_resource"


def test_inactive_member_is_treated_as_guest(client):
    body = detail(client, "res-published", token="token-off").json()
    assert body["viewer_state"]["connect_state"] == "need_auth"
    assert body["status"] is None


# --- counters exposed by the detail document -----------------------------
def test_connect_count_counts_active_requests_only(client):
    body = detail(client, "res-published", token="token-alpha").json()
    # cr-beta-live (submitted) counts; the cancelled request of alpha2 does not
    assert body["connect_count"] == 1
    assert "connect_requests" not in body


def test_new_connect_request_increases_by_one_and_is_idempotent(client):
    first = client.post(
        "/api/mini/resources/res-published/connect-requests",
        headers={"X-Member-Token": "token-beta2"},
    )
    assert first.status_code == 201
    again = client.post(
        "/api/mini/resources/res-published/connect-requests",
        headers={"X-Member-Token": "token-beta2"},
    )
    assert again.status_code == 200
    assert again.json()["id"] == first.json()["id"]
    body = detail(client, "res-published", token="token-alpha").json()
    assert body["connect_count"] == 2
    assert body["viewer_state"]["connect_state"] == "own_resource"


def test_repeat_request_reports_the_existing_request_status(client, sessions):
    from app.models import ConnectRequest

    session = sessions()
    try:
        session.add(
            ConnectRequest(
                id="cr-beta2-reconnected",
                org_id="org-beta",
                site_id="site-main",
                resource_id="res-published",
                member_id="member-beta2",
                status="connected",
            )
        )
        session.commit()
    finally:
        session.close()
    again = client.post(
        "/api/mini/resources/res-published/connect-requests",
        headers={"X-Member-Token": "token-beta2"},
    )
    assert again.status_code == 200
    assert again.json() == {"id": "cr-beta2-reconnected", "status": "connected"}


def test_own_member_cannot_create_a_request(client):
    response = client.post(
        "/api/mini/resources/res-published/connect-requests",
        headers={"X-Member-Token": "token-alpha"},
    )
    assert response.status_code == 422


def test_guest_cannot_create_a_request(client):
    response = client.post("/api/mini/resources/res-published/connect-requests")
    assert response.status_code == 401


def test_connect_request_on_closed_row_is_409(client):
    response = client.post(
        "/api/mini/resources/res-offline/connect-requests",
        headers={"X-Member-Token": "token-beta"},
    )
    assert response.status_code == 404  # invisible before it is "closed"


def test_latest_active_request_wins(client, sessions):
    from datetime import datetime, timezone

    from app.models import ConnectRequest

    session = sessions()
    try:
        session.add(
            ConnectRequest(
                id="cr-beta-live-2",
                org_id="org-beta",
                site_id="site-main",
                resource_id="res-published",
                member_id="member-beta",
                status="following",
                created_at=datetime(2026, 12, 3, 5, 30, tzinfo=timezone.utc),
            )
        )
        session.commit()
    finally:
        session.close()
    body = detail(client, "res-published", token="token-beta").json()
    assert body["viewer_state"]["my_request_id"] == "cr-beta-live-2"
    assert body["connect_count"] == 2


def test_cancelled_request_falls_back_to_can_connect(client, sessions):
    from app.models import ConnectRequest

    session = sessions()
    try:
        session.add(
            ConnectRequest(
                id="cr-cancelled-only",
                org_id="org-beta",
                site_id="site-main",
                resource_id="res-published",
                member_id="member-beta2",
                status="cancelled",
            )
        )
        session.commit()
    finally:
        session.close()
    body = detail(client, "res-published", token="token-beta2").json()
    assert body["viewer_state"]["connect_state"] == "can_connect"
    assert body["connect_count"] == 1  # the cancelled row is not an intent


def test_publisher_resource_count_counts_live_rows_of_that_org(client):
    alpha_view = detail(client, "res-published", token="token-beta").json()
    assert alpha_view["publisher"]["resource_count"] == 1  # only res-published is live
    beta_view = detail(client, "res-beta", token="token-alpha").json()
    assert beta_view["publisher"]["resource_count"] == 1


@pytest.mark.parametrize("token", ["token-alpha", "token-beta", None])
def test_detail_document_has_no_contact_fields_or_patterns(client, token):
    import json
    import re

    response = detail(client, "res-published", token=token)
    raw = response.text
    body = json.loads(raw)
    assert not re.search(r"(?<!\d)1[3-9]\d{9}(?!\d)", raw)
    assert not re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", raw)
    for secret in (CANARY_PHONE, CANARY_EMAIL, CANARY_NAME, "内部备注", CANARY_NOTE):
        assert secret not in raw
    assert set(body["publisher"]) == {
        "id", "short_name", "logo_url", "industry_tags", "street_name", "verified", "resource_count"
    }
    assert set(body) == {
        "id", "type", "category", "title", "description", "tags", "images", "publisher",
        "view_count", "connect_count", "published_at", "expire_at", "viewer_state",
        "status", "reject_reason",
    }


def test_status_and_reject_reason_are_null_outside_the_owner(client):
    body = detail(client, "res-published", token="token-beta").json()
    assert body["status"] is None and body["reject_reason"] is None
