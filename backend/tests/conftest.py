import asyncio
import os
import re
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.database.session import get_db
from app.main import app
from app.models import Base


@pytest.fixture
def client(tmp_path):
    postgres_url = os.environ.get("HRMS_TEST_DATABASE_URL")
    if os.environ.get("HRMS_REQUIRE_POSTGRES", "").lower() in {"1", "true", "yes"} and not postgres_url:
        raise RuntimeError(
            "HRMS_REQUIRE_POSTGRES is enabled but HRMS_TEST_DATABASE_URL is missing; refusing SQLite fallback"
        )
    schema_name = f"hrms_test_{uuid.uuid4().hex}"
    if postgres_url:
        if not postgres_url.startswith("postgresql+asyncpg://"):
            raise ValueError("HRMS_TEST_DATABASE_URL must use postgresql+asyncpg")
        if not re.fullmatch(r"hrms_test_[a-f0-9]{32}", schema_name):
            raise ValueError("Invalid generated PostgreSQL test schema name")
        admin_engine = create_async_engine(postgres_url, poolclass=NullPool)

        async def create_test_schema():
            async with admin_engine.begin() as connection:
                await connection.exec_driver_sql(f'CREATE SCHEMA "{schema_name}"')

        asyncio.run(create_test_schema())
        app.state.test_database_url = postgres_url
        app.state.test_database_connect_args = {"server_settings": {"search_path": schema_name}}
        engine = create_async_engine(postgres_url, poolclass=NullPool,
            connect_args=app.state.test_database_connect_args)
    else:
        database_path = tmp_path / "phase01.sqlite3"
        app.state.test_database_url = f"sqlite+aiosqlite:///{database_path}"
        engine = create_async_engine(app.state.test_database_url)
    sessions = async_sessionmaker(engine, expire_on_commit=False)

    async def create_schema():
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)

    asyncio.run(create_schema())

    async def override_get_db():
        async with sessions() as session:
            yield session

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestClient(app) as test_client:
            yield test_client
    finally:
        app.dependency_overrides.pop(get_db, None)
        asyncio.run(engine.dispose())
        if postgres_url:
            async def drop_test_schema():
                async with admin_engine.begin() as connection:
                    await connection.exec_driver_sql(f'DROP SCHEMA "{schema_name}" CASCADE')
            asyncio.run(drop_test_schema())
            asyncio.run(admin_engine.dispose())
            del app.state.test_database_url
            del app.state.test_database_connect_args
        else:
            del app.state.test_database_url
