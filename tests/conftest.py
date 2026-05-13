"""Shared test fixtures."""

import pytest
import pytest_asyncio


@pytest_asyncio.fixture
async def db():
    """In-memory SQLite database for each test."""
    from host.data.database import Database

    database = Database(":memory:")
    await database.connect()
    yield database
    await database.close()


@pytest_asyncio.fixture
async def repos(db):
    """All repositories backed by an in-memory DB."""
    from host.data.repository import AgentRepo, TaskRepo, MessageRepo, TraceRepo

    return {
        "agent": AgentRepo(db),
        "task": TaskRepo(db),
        "message": MessageRepo(db),
        "trace": TraceRepo(db),
    }
