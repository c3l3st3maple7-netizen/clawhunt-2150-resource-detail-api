"""Alembic round-trip and PostgreSQL 16 DDL generation."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]


def run_alembic(args: list[str], database_url: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "DATABASE_URL": database_url, "IMAGE_SIGNING_SECRET": "x"}
    result = subprocess.run(
        [sys.executable, "-m", "alembic", "-c", "alembic.ini", *args],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, result.stderr
    return result


def table_names(db_path: Path) -> set[str]:
    with sqlite3.connect(db_path) as connection:
        rows = connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    return {row[0] for row in rows}


def test_upgrade_downgrade_upgrade_on_a_real_database(tmp_path):
    db_path = tmp_path / "migration.db"
    url = f"sqlite:///{db_path}"

    run_alembic(["upgrade", "head"], url)
    first = table_names(db_path)
    assert {
        "organization",
        "member",
        "resource",
        "resource_image",
        "connect_request",
        "resource_view_day",
        "alembic_version",
    } <= first

    run_alembic(["downgrade", "base"], url)
    assert table_names(db_path) == {"alembic_version"}

    run_alembic(["upgrade", "head"], url)
    assert table_names(db_path) == first


def test_head_is_single_and_matches_the_models():
    from alembic.config import Config
    from alembic.script import ScriptDirectory

    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    script = ScriptDirectory.from_config(config)
    heads = script.get_heads()
    assert len(heads) == 1
    revision = script.get_current_head()
    assert revision == "0001_resource_detail"


def test_postgresql_16_ddl_is_generated_with_native_types(tmp_path):
    """Offline mode: the same migration rendered for the PostgreSQL dialect."""
    url = "postgresql+psycopg://poc@localhost:5432/member_space_2150"
    result = run_alembic(["upgrade", "head", "--sql"], url)
    ddl = result.stdout

    assert "CREATE TABLE organization" in ddl
    assert "JSONB" in ddl
    assert "TIMESTAMP WITH TIME ZONE" in ddl
    assert "PRIMARY KEY (resource_id, actor_key, view_day)" in ddl
    assert "CONSTRAINT uq_member_token_hash UNIQUE (token_hash)" in ddl
    assert "CONSTRAINT uq_resource_image_key UNIQUE (resource_id, object_key)" in ddl

    downgrade = run_alembic(["downgrade", "head:base", "--sql"], url).stdout
    for table in ("resource_view_day", "connect_request", "resource_image", "resource", "member", "organization"):
        assert f"DROP TABLE {table}" in downgrade


def test_models_and_migration_do_not_drift(tmp_path):
    """`alembic check`: autogenerate sees no difference after upgrade head."""
    db_path = tmp_path / "drift.db"
    url = f"sqlite:///{db_path}"
    run_alembic(["upgrade", "head"], url)
    result = run_alembic(["check"], url)
    assert "No new upgrade operations detected" in result.stdout + result.stderr
