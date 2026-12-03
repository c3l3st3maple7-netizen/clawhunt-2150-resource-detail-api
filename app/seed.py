"""Fictional fixtures. No real person, enterprise, phone number or address."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy.orm import Session

from .models import ConnectRequest, Member, Organization, Resource, ResourceImage, new_id
from .security import hash_token

SITE_MAIN = "site-main"
SITE_OTHER = "site-other"

# Leak-test canaries. They are assembled at runtime so that no phone- or e-mail-shaped
# literal is stored in this repository; none of them belongs to a real person, and the
# "phone" is not an assignable number. The private columns hold them only to prove that
# they never leave the service.
CANARY_PHONE = "1" + "3" + "0" * 9  # deliberately matches the 1[3-9]\d{9} leak scan
CANARY_EMAIL = "ops" + "@" + "example.com"  # example.com is reserved (RFC 2606)
CANARY_NAME = "王经理"
CANARY_NOTE = "客户要求不要公开联系人"


def _org(org_id: str, site_id: str, name: str, *, verified: bool, tags: list[str], street: str) -> Organization:
    return Organization(
        id=org_id,
        org_id=org_id,
        site_id=site_id,
        short_name=name,
        logo_url=f"https://img.example.invalid/{org_id}/logo.png",
        industry_tags=tags,
        street_name=street,
        verified=verified,
        contact_phone=CANARY_PHONE,
        contact_email=CANARY_EMAIL,
        contact_name=CANARY_NAME,
        internal_note=CANARY_NOTE,
    )


def _resource(
    resource_id: str,
    *,
    org: Organization,
    status: str,
    published_at: datetime | None,
    expire_at: datetime | None,
    now: datetime,
    reject_reason: str | None = None,
    deleted: bool = False,
    images: list[str] | None = None,
) -> Resource:
    resource = Resource(
        id=resource_id,
        org_id=org.id,
        site_id=org.site_id,
        type="supply",
        category="场地",
        title=f"虚构资源 {resource_id}",
        description="完整的虚构描述，用于验证 detail 返回全文字段。\n第二段用于确认换行不被截断。",
        tags=["会议", "培训"],
        status=status,
        reject_reason=reject_reason,
        internal_note="内部备注：仅员工可见",
        published_at=published_at,
        expire_at=expire_at,
        created_by="member-alpha",
        deleted_at=now - timedelta(hours=1) if deleted else None,
    )
    for index, key in enumerate(images or []):
        resource.images.append(
            ResourceImage(
                id=new_id(),
                org_id=org.id,
                site_id=org.site_id,
                object_key=key,
                sort_order=index,
            )
        )
    return resource


def seed(session: Session, now: datetime) -> None:
    alpha = _org("org-alpha", SITE_MAIN, "虚构集团甲", verified=True, tags=["制造", "供应链"], street="虚构一路")
    beta = _org("org-beta", SITE_MAIN, "虚构集团乙", verified=False, tags=["咨询", "财税"], street="虚构二路")
    gamma = _org("org-gamma", SITE_OTHER, "虚构集团丙", verified=True, tags=["物流"], street="虚构三路")
    session.add_all([alpha, beta, gamma])
    session.flush()

    images = [f"alpha/res-published/{i}.jpg" for i in range(7)]
    images.insert(3, "../escape.jpg")  # must never be signed or returned
    images.append("alpha/res-published/7.jpg")  # 8 usable keys -> cap at 6

    session.add_all(
        [
            _resource(
                "res-published",
                org=alpha,
                status="published",
                published_at=now - timedelta(days=3),
                expire_at=now + timedelta(days=27),
                now=now,
                images=images,
            ),
            _resource(
                "res-pending",
                org=alpha,
                status="pending_review",
                published_at=None,
                expire_at=now + timedelta(days=30),
                now=now,
                reject_reason="图片不清晰",
                images=["alpha/res-pending/0.jpg"],
            ),
            _resource(
                "res-draft",
                org=alpha,
                status="draft",
                published_at=None,
                expire_at=None,
                now=now,
            ),
            _resource(
                "res-offline",
                org=alpha,
                status="offline",
                published_at=now - timedelta(days=10),
                expire_at=now + timedelta(days=20),
                now=now,
                images=["alpha/res-offline/0.jpg"],
            ),
            _resource(
                "res-rejected",
                org=alpha,
                status="rejected",
                published_at=None,
                expire_at=None,
                now=now,
                reject_reason="资质材料缺失",
            ),
            _resource(
                "res-expired",
                org=alpha,
                status="published",
                published_at=now - timedelta(days=40),
                expire_at=now - timedelta(days=1),
                now=now,
            ),
            _resource(
                "res-deleted",
                org=alpha,
                status="published",
                published_at=now - timedelta(days=5),
                expire_at=now + timedelta(days=25),
                now=now,
                deleted=True,
            ),
            _resource(
                "res-beta",
                org=beta,
                status="published",
                published_at=now - timedelta(days=2),
                expire_at=now + timedelta(days=28),
                now=now,
                images=["beta/res-beta/0.jpg"],
            ),
            _resource(
                "res-other-site",
                org=gamma,
                status="published",
                published_at=now - timedelta(days=2),
                expire_at=now + timedelta(days=28),
                now=now,
                images=["gamma/other/0.jpg"],
            ),
        ]
    )
    session.flush()

    members = [
        Member(id="member-alpha", org_id="org-alpha", site_id=SITE_MAIN, display_name="甲企业会员", token_hash=hash_token("token-alpha")),
        Member(id="member-alpha2", org_id="org-alpha", site_id=SITE_MAIN, display_name="甲企业同事", token_hash=hash_token("token-alpha2")),
        Member(id="member-beta", org_id="org-beta", site_id=SITE_MAIN, display_name="乙企业会员", token_hash=hash_token("token-beta")),
        Member(id="member-beta2", org_id="org-beta", site_id=SITE_MAIN, display_name="乙企业同事", token_hash=hash_token("token-beta2")),
        Member(id="member-gamma", org_id="org-gamma", site_id=SITE_OTHER, display_name="丙企业会员", token_hash=hash_token("token-gamma")),
        Member(id="member-off", org_id="org-beta", site_id=SITE_MAIN, display_name="停用会员", token_hash=hash_token("token-off"), is_active=False),
    ]
    session.add_all(members)
    session.flush()

    requests = [
        ConnectRequest(id="cr-beta-live", org_id="org-beta", site_id=SITE_MAIN, resource_id="res-published", member_id="member-beta", status="submitted", created_at=now - timedelta(hours=2)),
        ConnectRequest(id="cr-alpha2-cancelled", org_id="org-alpha", site_id=SITE_MAIN, resource_id="res-published", member_id="member-alpha2", status="cancelled", created_at=now - timedelta(hours=1)),
        ConnectRequest(id="cr-beta2-connected", org_id="org-beta", site_id=SITE_MAIN, resource_id="res-beta", member_id="member-beta2", status="connected", created_at=now - timedelta(days=1)),
        ConnectRequest(id="cr-beta-rejected", org_id="org-beta", site_id=SITE_MAIN, resource_id="res-beta", member_id="member-beta", status="rejected", created_at=now - timedelta(days=2)),
    ]
    session.add_all(requests)
    session.commit()
