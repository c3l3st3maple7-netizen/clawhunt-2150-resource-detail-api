# S3-MINI-031 · 资源详情接口 `GET /api/mini/resources/{id}`

会员空间平台 · 会员小程序 v1 · 资源详情接口（字段白名单与对接状态）。
All fixtures are fictional; no real person, enterprise, phone number or address is used.

| | |
| --- | --- |
| Endpoint | `GET /api/mini/resources/{resource_id}` |
| Stack | Python 3.11+ · FastAPI · SQLAlchemy 2 · Alembic · PostgreSQL 16 (JSONB, `timestamptz`) · Redis (view-dedupe backend) |
| Tests | 81 pytest cases — 80 on SQLite (fast loop) **and all 81 on live PostgreSQL 16.4** (see `docs/pg16-test-results.txt`) |
| Static checks | `ruff check` 0 findings · `mypy` 0 findings |
| Extra | real `uvicorn` HTTP smoke (12 checks, including the Redis backend over TCP) · offline deterministic view-counter demo (`docs/demo-view-count.txt`) |

## Run and test

```bash
python3 -m venv .venv && . .venv/bin/activate
pip install -r requirements-dev.txt          # requirements.txt alone is enough for production

# 0) offline demo: the view counter end to end, no server, no network, no Redis
python -m scripts.demo_view_count            # prints the stored counter after every view

# 1) fast loop (SQLite, no server needed)
pytest -q

# 2) schema + server
export DATABASE_URL=postgresql+psycopg://USER:PASSWORD@localhost:5432/member_space_2150
export IMAGE_SIGNING_SECRET=...              # HMAC key for image links (required when APP_ENV=production)
export APP_TZ=Asia/Shanghai                  # natural-day boundary for view dedupe
export REDIS_URL=redis://localhost:6379/0    # optional: enables the Redis dedupe backend
alembic upgrade head
uvicorn app.main:app --port 8000

# 3) one-command live PostgreSQL 16 verification (dedicated DB, dropped afterwards)
PGHOST=localhost PGUSER=postgres ./scripts/verify_pg16.sh
```

`.env.example` lists every variable; the application reads the process environment only (no
`.env` loader, no secret in the repository). `APP_ENV=production` refuses to boot with the
sample signing key.

The two helper endpoints (create a connect request, read the raw counter) are **test/demo
scaffolding, not part of this ticket**, and are not registered unless `DEMO_ROUTES=1`. With the
flag off, `/openapi.json` contains exactly one path — the contracted one.

```bash
export DEMO_ROUTES=1
python -m scripts.seed_demo                  # load the fictional fixtures (demo only)
```

## Response contract

`ResourceDetailOut` — `extra="forbid"`, no `from_attributes`, values copied field by field in
`app/service.py:build_detail`, so an ORM row can never be serialised directly and a column
added later cannot leak.

```
id, type, category, title, description (full text), tags[],
images[] (≤6 signed links, 1 hour), publisher{id, short_name, logo_url,
industry_tags, street_name, verified, resource_count},
view_count, connect_count, published_at, expire_at,
viewer_state{connect_state, my_request_id},
status, reject_reason            ← null unless the viewer belongs to the publishing org
```

Private publisher columns (`contact_phone`, `contact_email`, `contact_name`, `internal_note`)
exist in the schema **on purpose** so the leak tests are real: the response is scanned for
phone/email patterns and for those exact values in every viewer state. The values are
runtime-assembled canaries (`app/seed.py`: `CANARY_PHONE` / `CANARY_EMAIL` / `CANARY_NAME`),
so no phone- or e-mail-shaped literal is stored in the repository; none of them is a real
person and `example.com` is reserved by RFC 2606.

### Request headers

| Header | Meaning |
| --- | --- |
| `X-Member-Token` | Bearer token of an active member. Unknown, oversized, inactive or soft-deleted members are treated as guests (never a 401 that would reveal token validity). |
| `X-Device-Id` | Guest view-dedupe key. Malformed or absent → the guest view is not counted. |
| `X-Site-Id` | Space selector. An authenticated member's own site is authoritative; the header may only be omitted (their site is used) or must match it. A contradicting header is a 404, never a way around tenancy. |

Responses carry `Cache-Control: private, no-store` and `Vary: X-Member-Token, X-Device-Id,
X-Site-Id`, because the body is viewer-specific and must not be served from a shared cache.

## `connect_state`

| state | when |
| --- | --- |
| `closed` | status `offline`/`rejected`, or `expire_at <= now` — evaluated first, so the value is reachable: such rows are 404 for everyone outside the publishing org |
| `own_resource` | viewer belongs to the publishing org/site and the row is live (also `pending_review`: the owner sees it with `status`) |
| `need_auth` | no/invalid member token |
| `requested` | an active request exists (`submitted`/`following`/`connected`, not soft-deleted); `my_request_id` is the newest one |
| `can_connect` | authenticated, other org, live row, no active request |

Precedence: `closed` → `own_resource` → `need_auth` → `requested` → `can_connect`.
A `cancelled`/`rejected`/soft-deleted request does not block a new one, and `connect_count`
counts active intents only.

## Visibility and tenancy

* `deleted_at` set → 404 for everyone (owner included).
* Row of another `site_id` → 404; a member is bound to one site and a mismatched
  `X-Site-Id` header is not a way around it.
* `draft` / `pending_review` / `offline` / `rejected` / expired → 404 for non-owners,
  200 + `status` (+ `reject_reason`) for the publishing org.
* Every hidden cause returns the identical body `{"detail":"RESOURCE_NOT_FOUND"}`,
  so the endpoint is not an existence oracle. Guests without a valid token are 200
  with `need_auth` on live rows.
* Soft-deleted members, connect requests and images are excluded everywhere.

## View counting

`view_count` increments once per actor × resource × **natural day** and only after the
response is sent (FastAPI background task), so the detail read stays fast. The increment
happens on the request whose dedupe insert succeeds — the first view of that actor/day. A
later view the same day hits the existing key and does **not** increment; that is the unique
violation the PostgreSQL log shows in `docs/pg16-test-results.txt`. `docs/demo-view-count.txt`
and `scripts/demo_view_count.py` replay this offline with the stored counter printed after
every request (1, 1, 1, 2, 2, 3 for three views on day 1, two on day 2, and one other member).

* Key: `member:{id}` or `device:{id}`; a guest without `X-Device-Id` is **not** counted
  (counting by IP would merge users and counts nothing reproducible). Malformed device
  ids are ignored rather than guessed. `actor_key` is `VARCHAR(160)`, which fits
  `device:` + the maximum 128-character device id.
* Day boundary follows `APP_TZ` (default `Asia/Shanghai`), not UTC — tests pin
  15:59:59Z/16:00:01Z to prove 23:59 vs 00:00 in the client's timezone.
* Backend A (default when `REDIS_URL` is unset): primary-key insert into `resource_view_day`
  + relative `UPDATE resource SET view_count = view_count + 1`. The unique key makes the
  check-and-increment atomic on PostgreSQL under concurrency; the losing request gets a
  unique violation and does not increment.
* Backend B (`REDIS_URL` set): `SADD resource-view:{day}:{resource}` in MULTI/EXEC with a
  TTL that ends just after local midnight, then the same relative counter update.
* `view_count` in the body is the value read before the increment (the first view returns the
  pre-increment number). This is deliberate and covered by a test.

## Images

At most **6** (hard cap in code, `IMAGE_LIMIT` can only lower it), deterministic order by
`sort_order` then key, blanks/duplicates/unsafe/soft-deleted keys dropped. Keys are opaque
object-store paths (`^(?!/)[A-Za-z0-9][A-Za-z0-9._/-]*$`, no `..`, no `//`), never URLs; each
is signed with HMAC-SHA256 over `key|expires` using `IMAGE_SIGNING_SECRET` and expires in 1
hour. `ImageSigner.verify()` rejects tampered links and **always enforces expiry**, including
when the caller does not pass a clock.

## Migrations

`alembic/versions/0001_resource_detail.py` creates all six tables with the platform
conventions (UUID-shaped `id`, `org_id`, `site_id`, `created_at/by`, `updated_at`,
`deleted_at`, `CHECK` constraints, composite PK for the daily dedupe key).
Verified: `upgrade → check` (no drift) `→ downgrade base → upgrade` on SQLite and on live
PostgreSQL 16.4; the PG DDL renders `JSONB`, `timestamp with time zone`,
`actor_key VARCHAR(160)` and `PRIMARY KEY (resource_id, actor_key, view_day)`.

## Acceptance criteria → tests

| AC | Tests |
| --- | --- |
| 1. pytest covers all five `connect_state` values | `test_connect_state_*`, `test_all_five_states_are_reachable` |
| 2. pending row: 404 for another enterprise, 200 + `status` for its own | `test_pending_resource_is_404_for_*`, `test_pending_resource_is_200_with_status_for_own_enterprise` |
| 3. same user, same day, 3 views → `view_count` +1 | `test_three_views_same_user_same_day_add_one`, `test_natural_day_boundary_is_asia_shanghai_not_utc`, `test_sql_deduper_is_atomic_under_real_concurrency` |
| 4. no contact field, no phone/email pattern in the JSON | `test_detail_document_has_no_contact_fields_or_patterns`, `test_response_model_rejects_an_orm_object_and_unknown_fields` |

## Robustness covered by the suite

* Five hidden causes share one 404 body; a 404 never writes a view row.
* Tenancy: other-site rows, contradictory `X-Site-Id`, inactive/soft-deleted members.
* Soft-deleted connect requests stop counting as an intent; soft-deleted images are not signed.
* Image cap cannot be raised by configuration, `limit<=0` returns none, unsafe keys are dropped,
  `logo_url` is blank outside `http(s)`, `javascript:`/`data:` can never be echoed.
* UTF-8 `description` keeps newlines and full text; timestamps are UTC-aware.
* Oversized identifiers/tokens are plain 404/guest; tokens are stored only as SHA-256 digests.
* OpenAPI advertises exactly the whitelist fields and the five-value enum.

## Layout

```
app/
  config.py     env-only settings (DATABASE_URL, REDIS_URL, IMAGE_SIGNING_SECRET, APP_TZ, APP_ENV…)
  db.py         engine/session factories (SQLite pragmas, PG pool)
  models.py     6 tables + status enums + platform columns
  schemas.py    Pydantic whitelists (extra="forbid", no from_attributes)
  security.py   token hashing, object-key validation, HMAC image links
  service.py    visibility, connect_state, counters, image selection, detail assembly
  views.py      SQL and Redis dedupe backends (atomic counter update)
  seed.py       fictional fixtures used by tests and the demo seeder
  main.py       FastAPI route, dependencies, demo-only helpers
alembic/        env.py + 0001 migration
scripts/        verify_pg16.sh (live PG round-trip), seed_demo.py, demo_view_count.py (offline counter demo)
tests/          conftest + 5 test modules (acceptance/boundaries, views, images, hardening, migrations)
docs/           test-results.txt, pg16-test-results.txt, demo-view-count.txt
.env.example    every environment variable, no secrets
```

## Integration points (stubs to replace)

* **Auth**: `Member.token_hash` compares SHA-256 of `X-Member-Token` (pepper via
  `MEMBER_TOKEN_PEPPER`). Swap `get_member` for the platform's session/SSO dependency.
* **Object storage**: `ImageSigner` formats `{IMAGE_URL_BASE}/{key}?expires&sig`. Replace
  with a provider SDK presigner (OSS/COS/S3) keeping the 3600 s TTL and the 6-image cap.
* **Redis**: set `REDIS_URL` to enable the Redis dedupe backend; without it the SQL
  backend is used (same semantics, no extra infrastructure for tests).
* **Publisher data**: `Organization` stands in for the CRM/member-center master data;
  `resource_count` is computed live (published, not deleted, not expired, same site).

## Decisions and known limits

1. IDs are UUIDs stored as `VARCHAR(36)` (UUID-shaped) rather than the native `uuid` type, so
   the same schema runs on SQLite for the fast loop; production values are real UUIDs.
2. Redis is the contract backend for view dedupe; the SQL backend exists for environments
   without Redis (the verification environment has no `redis-server`) and has identical semantics. The Redis
   path is exercised over a real TCP socket with `fakeredis`.
3. `view_count` is read before the asynchronous increment (first view returns the previous
   number); the contract asks for an async +1, not a read-after-write guarantee.
4. A guest with no `X-Device-Id` is not counted — there is no reproducible actor key.
5. `publisher.resource_count` counts the publisher's live (published, unexpired, undeleted)
   rows in the same site.
6. No rate limiting / abuse protection on the detail endpoint — outside this ticket; assume
   gateway-level limiting.
7. No third-party SDK that sends data abroad; every dependency is a server-side library and
   configuration/secrets come only from the environment.
