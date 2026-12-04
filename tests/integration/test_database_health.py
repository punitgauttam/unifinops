from __future__ import annotations

import os

import pytest


@pytest.mark.integration
def test_postgres_service_is_reachable() -> None:
    database_url = os.getenv("DATABASE_URL")
    if not database_url:
        pytest.skip("DATABASE_URL is not set; start the integration service first")

    import psycopg

    # psycopg accepts a libpq-style URL; normalize the SQLAlchemy driver suffix if present.
    connection_url = database_url.replace("postgresql+psycopg://", "postgresql://", 1)
    with psycopg.connect(connection_url, connect_timeout=5) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            assert cursor.fetchone() == (1,)
