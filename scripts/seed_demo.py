"""Seed the configured database with the fictional fixtures (demo only).

    DATABASE_URL=postgresql+psycopg://poc@localhost/member_space_2150 \\
        IMAGE_SIGNING_SECRET=... python -m scripts.seed_demo
"""

from __future__ import annotations

from datetime import datetime, timezone

from app.config import get_settings
from app.db import build_engine, build_session_factory
from app.models import Base
from app.seed import seed


def main() -> None:
    settings = get_settings()
    engine = build_engine(settings.database_url)
    Base.metadata.create_all(engine)  # use Alembic in real environments
    sessions = build_session_factory(engine)
    session = sessions()
    try:
        seed(session, datetime.now(timezone.utc))
    finally:
        session.close()
    print("seeded fictional fixtures into", settings.database_url)


if __name__ == "__main__":
    main()
