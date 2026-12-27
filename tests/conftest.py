from contextlib import nullcontext
from pathlib import Path
from uuid import uuid4

import pytest
from psycopg import sql

from app.storage.db import open_db


@pytest.fixture(autouse=True)
def offline_startup(monkeypatch):
    monkeypatch.setattr("app.main.ConnectionPool", lambda *a, **kw: nullcontext())
    monkeypatch.setattr("app.main.get_embedder", lambda: None)


@pytest.fixture(scope="session")
def sandbox():
    schema = sql.Identifier("test_" + uuid4().hex)
    path = sql.SQL("SET search_path TO {}").format(schema)
    with open_db() as admin:
        admin.execute(sql.SQL("CREATE SCHEMA {}").format(schema))
        try:
            admin.execute(path)
            admin.execute("CREATE TABLE test_users(id uuid primary key)")
            schema_sql = Path("supabase/schema.sql").read_text()
            admin.execute(schema_sql.replace("auth.users", "test_users"))
            yield admin, path
        finally:
            admin.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(schema))


@pytest.fixture
def database(sandbox):
    admin, path = sandbox
    admin.execute(
        "TRUNCATE test_users RESTART IDENTITY CASCADE;"
        "INSERT INTO test_users SELECT lpad(i::text,32,'0')::uuid "
        "FROM generate_series(1,2) i"
    )

    def connect():
        db = open_db()
        db.execute(path)
        return db

    return connect


@pytest.fixture
def connection(database, sandbox):
    return sandbox[0]
