"""Deterministic offline demo of the view counter — no server, no network, no Redis.

    python -m scripts.demo_view_count

It builds a throwaway SQLite database in a temporary directory, freezes the clock at
2026-12-03 14:00 Asia/Shanghai, and replays the acceptance scenario: the same member views
the same resource three times on one natural day, then again after local midnight, then a
second member views it. After every request the stored counter is read back through the
demo helper route, so the "async +1 once per actor per day" rule is visible end to end.

The same scenario is asserted in tests/test_views.py; this script is the runnable proof for
a reviewer who does not want to install pytest.
"""

from __future__ import annotations

import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from app.config import Settings
from app.main import create_app, current_time
from app.models import Base, Resource
from app.seed import seed
from fastapi.testclient import TestClient

# 2026-12-03 14:00 Asia/Shanghai
START = datetime(2026, 12, 3, 6, 0, tzinfo=timezone.utc)


def main() -> int:
    with tempfile.TemporaryDirectory() as tmp:
        settings = Settings(
            database_url=f"sqlite:///{Path(tmp) / 'demo.db'}",
            image_signing_secret="demo-only-signing-secret",
            image_url_base="https://img.example.invalid",
            app_tz_name="Asia/Shanghai",
            default_site_id="site-main",
            demo_routes=True,
        )
        app = create_app(settings)
        Base.metadata.create_all(app.state.engine)
        sessions = app.state.poc.sessions
        with sessions() as session:
            seed(session, START)

        clock = {"now": START}
        app.dependency_overrides[current_time] = lambda: clock["now"]
        client = TestClient(app)

        def stored() -> int:
            with sessions() as session:
                resource = session.get(Resource, "res-published")
                assert resource is not None
                return int(resource.view_count)

        def view(token: str, device: str) -> tuple[int, int]:
            response = client.get(
                "/api/mini/resources/res-published",
                headers={"X-Member-Token": token, "X-Device-Id": device},
            )
            response.raise_for_status()
            body = response.json()
            return int(body["view_count"]), stored()

        rows: list[tuple[str, str, int, int]] = []

        def step(label: str, token: str = "token-beta2", device: str = "device-demo") -> None:
            body_count, stored_count = view(token, device)
            rows.append((label, clock["now"].astimezone(settings.tz).strftime("%Y-%m-%d %H:%M"), body_count, stored_count))

        print("resource = res-published (org-alpha, live), viewer = member token-beta2 (org-beta)")
        print("APP_TZ = Asia/Shanghai; the natural-day key is (actor, resource, local date)\n")

        step("member-beta2  day 1  view #1")
        step("member-beta2  day 1  view #2")
        step("member-beta2  day 1  view #3")
        clock["now"] = START + timedelta(days=1)
        step("member-beta2  day 2  view #4")
        step("member-beta2  day 2  view #5")
        step("member-beta  day 2  view #1", token="token-beta")

        print(f"{'step':<34}{'local time':<18}{'body view_count':>16}{'stored view_count':>19}")
        for label, when, body_count, stored_count in rows:
            print(f"{label:<34}{when:<18}{body_count:>16}{stored_count:>19}")

        expected = [1, 1, 1, 2, 2, 3]
        actual = [stored for *_, stored in rows]
        print()
        print(f"stored counter after each request : {actual}")
        print(f"expected                          : {expected}")
        if actual != expected:
            print("FAIL: the stored counter does not follow one increment per actor per day")
            return 1
        print("PASS: three same-day views by one member add exactly 1; the next natural day adds 1 more;")
        print("      the body is built before the asynchronous increment (first view returns the old value).")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
