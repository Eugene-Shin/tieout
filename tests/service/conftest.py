import os
from collections.abc import Iterator
from pathlib import Path

import psycopg
import pytest

MIGRATIONS = Path(__file__).parents[2] / "api" / "src" / "main" / "resources" / "db" / "migration"


@pytest.fixture
def dsn() -> Iterator[str]:
    """API의 마이그레이션으로 만든 빈 DB. 워커와 같은 권한으로 접속한다."""
    admin = os.environ.get("TIEOUT_TEST_DSN", "host=localhost user=postgres dbname=postgres")
    schema = f"worker_test_{os.getpid()}"
    try:
        db = psycopg.connect(admin, autocommit=True)
    except psycopg.OperationalError:
        if "CI" in os.environ:
            raise
        pytest.skip("PostgreSQL이 없다(api/README.md)")
    with db:
        if not db.execute("SELECT 1 FROM pg_roles WHERE rolname = 'tieout_worker'").fetchone():
            db.execute("CREATE ROLE tieout_worker LOGIN")
        db.execute(f"DROP SCHEMA IF EXISTS {schema} CASCADE")
        db.execute(f"CREATE SCHEMA {schema}")
        db.execute(f"GRANT USAGE ON SCHEMA {schema} TO tieout_worker")
        db.execute(f"SET search_path TO {schema}")
        for path in sorted(MIGRATIONS.glob("V*.sql"), key=lambda p: int(p.name[1:].split("_")[0])):
            db.execute(path.read_text(encoding="utf-8").replace("${worker}", "tieout_worker"))
        yield f"{admin} options='-c search_path={schema} -c role=tieout_worker'"
        db.execute(f"DROP SCHEMA {schema} CASCADE")
