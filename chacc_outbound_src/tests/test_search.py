"""Searching messages, on SQLite and, when OUTBOUND_TEST_DATABASE_URL is set, on PostgreSQL.

The PostgreSQL database name must end in ``_test``: the outbound tables are dropped after each test.
"""

import asyncio
import os

import pytest
from sqlalchemy.dialects import postgresql
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from ..models import Outbound
from ..routes import PaginationParams, list_outbounds

POSTGRES_URL = os.environ.get("OUTBOUND_TEST_DATABASE_URL", "").strip()


@pytest.fixture(params=["sqlite", "postgresql"])
def database_url(request):
    if request.param == "sqlite":
        return "sqlite+aiosqlite:///:memory:"
    if not POSTGRES_URL:
        pytest.skip("OUTBOUND_TEST_DATABASE_URL is not set")
    if not (make_url(POSTGRES_URL).database or "").endswith("_test"):
        pytest.fail("OUTBOUND_TEST_DATABASE_URL must name a database ending in '_test'")
    return POSTGRES_URL


def list_messages(db, search):
    return list_outbounds(
        params=PaginationParams(paging=True, page=1, size=10),
        module_name=None,
        channel=None,
        status=None,
        search=search,
        service=None,
        db=db,
        current_user=None,
    )


def message(name):
    return Outbound(
        module_name=f"module_{name}",
        recipient_id="1",
        channel="email",
        subject=f"Subject {name}",
        body=f"Body {name}",
        recipient_contact=f"{name}@example.com",
    )


def search_results(database_url, make_term):
    """Save two messages, search with a term built from the first, return the subjects found."""

    async def run():
        engine = create_async_engine(database_url)
        table = Outbound.__table__
        try:
            async with engine.begin() as connection:
                await connection.run_sync(lambda sync: table.create(sync, checkfirst=True))
            async with async_sessionmaker(engine, expire_on_commit=False)() as db:
                first, second = message("asha"), message("juma")
                db.add_all([first, second])
                await db.commit()
                response = await list_messages(db, make_term(first))
            assert response.total == len(response.data)
            return [item.subject for item in response.data]
        finally:
            async with engine.begin() as connection:
                await connection.run_sync(lambda sync: table.drop(sync, checkfirst=True))
            await engine.dispose()

    return asyncio.run(run())


@pytest.mark.parametrize(
    "make_term",
    [
        lambda m: str(m.uuid),
        lambda m: str(m.uuid).upper(),
        lambda m: str(m.uuid)[-12:],
        lambda m: "MODULE_asha",
        lambda m: "Asha@example",
        lambda m: "subject ASHA",
        lambda m: "body asha",
    ],
    ids=["uuid", "uuid-uppercase", "part-of-uuid", "module", "contact", "subject", "body"],
)
def test_search_finds_the_matching_message(database_url, make_term):
    assert search_results(database_url, make_term) == ["Subject asha"]


def test_search_without_a_match_returns_an_empty_list(database_url):
    assert search_results(database_url, lambda m: "nothing like this") == []


def test_search_compares_the_uuid_as_text_on_postgresql():
    """Runs without a PostgreSQL server, which has no ILIKE for uuid columns."""

    class StatementCaptured(Exception):
        pass

    class CapturingSession:
        async def execute(self, statement):
            raise StatementCaptured(str(statement.compile(dialect=postgresql.dialect())))

    with pytest.raises(StatementCaptured) as captured:
        asyncio.run(list_messages(CapturingSession(), "new"))

    assert "CAST(outbound_messaging.uuid AS VARCHAR) ILIKE" in str(captured.value)
