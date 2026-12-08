"""Throwaway per-module PostgreSQL database helper for isolated integration tests."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from urllib.parse import urlparse, urlunparse

import psycopg


def create_isolated_db(base_psycopg_url: str, *, prefix: str = "opspilot_test") -> tuple[str, str]:
    """Create a throwaway database cloned from the migrated template DB."""
    parsed = urlparse(base_psycopg_url)
    template_db = parsed.path.lstrip("/") or "opspilot"
    iso_db = f"{prefix}_{uuid.uuid4().hex[:10]}"
    admin_url = urlunparse(parsed._replace(path="/postgres"))
    with psycopg.connect(admin_url, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = %s AND pid <> pg_backend_pid()",
                (template_db,),
            )
            cur.execute(f'CREATE DATABASE "{iso_db}" TEMPLATE "{template_db}"')
    iso_psycopg_url = urlunparse(parsed._replace(path=f"/{iso_db}"))
    iso_sa_url = iso_psycopg_url.replace("postgresql://", "postgresql+psycopg://", 1)
    # Clear any rows copied from the shared template DB so each module starts clean.
    with psycopg.connect(iso_psycopg_url, autocommit=True) as iso_conn:
        with iso_conn.cursor() as iso_cur:
            iso_cur.execute(
                "SELECT tablename FROM pg_tables WHERE schemaname = 'app' "
                "AND tablename NOT IN ('allowed_transitions', 'execution_transitions') "
                "ORDER BY tablename"
            )
            tables = [f'app."{row[0]}"' for row in iso_cur.fetchall()]
            if tables:
                iso_cur.execute(f"TRUNCATE TABLE {', '.join(tables)} RESTART IDENTITY CASCADE")
    return iso_sa_url, iso_psycopg_url


def drop_isolated_db(base_psycopg_url: str, iso_db_url: str) -> None:
    """Terminate connections to and drop the throwaway database."""
    iso_db = urlparse(iso_db_url).path.lstrip("/")
    parsed = urlparse(base_psycopg_url)
    admin_url = urlunparse(parsed._replace(path="/postgres"))
    with psycopg.connect(admin_url, autocommit=True) as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = %s AND pid <> pg_backend_pid()",
                (iso_db,),
            )
            cur.execute(f'DROP DATABASE IF EXISTS "{iso_db}"')


def isolated_module_urls(base_sa_url: str, *, prefix: str) -> Iterator[tuple[str, str]]:
    """Context-style generator yielding (sqlalchemy_url, psycopg_url) for a throwaway DB."""
    base_psycopg = base_sa_url.replace("postgresql+psycopg://", "postgresql://", 1)
    iso_sa, iso_psy = create_isolated_db(base_psycopg, prefix=prefix)
    try:
        yield iso_sa, iso_psy
    finally:
        drop_isolated_db(base_psycopg, iso_psy)
