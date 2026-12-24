import pytest
from fastapi import HTTPException
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.api.routes import branches, create_department
from app.models import Base, Branch, Membership, Organization, User
from app.schemas.auth import DepartmentCreate


@pytest.mark.asyncio
async def test_branch_list_is_scoped_to_membership_organization():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as db:
        org_a = Organization(name="A", slug="a")
        org_b = Organization(name="B", slug="b")
        user = User(email="a@example.test", full_name="A User", password_hash="not-used")
        db.add_all([org_a, org_b, user])
        await db.flush()
        member = Membership(organization_id=org_a.id, user_id=user.id)
        branch_a = Branch(organization_id=org_a.id, name="A HQ", code="HQ")
        branch_b = Branch(organization_id=org_b.id, name="B HQ", code="HQ")
        db.add_all([member, branch_a, branch_b])
        await db.flush()

        result = await branches(membership=member, db=db)
        assert [item.id for item in result] == [branch_a.id]
    await engine.dispose()


@pytest.mark.asyncio
async def test_department_cannot_reference_another_tenants_branch():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as connection:
        await connection.run_sync(Base.metadata.create_all)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as db:
        org_a = Organization(name="A", slug="a")
        org_b = Organization(name="B", slug="b")
        user = User(email="a@example.test", full_name="A User", password_hash="not-used")
        db.add_all([org_a, org_b, user])
        await db.flush()
        member = Membership(organization_id=org_a.id, user_id=user.id)
        foreign_branch = Branch(organization_id=org_b.id, name="B HQ", code="HQ")
        db.add_all([member, foreign_branch])
        await db.flush()

        with pytest.raises(HTTPException) as error:
            await create_department(
                payload=DepartmentCreate(name="Finance", code="FIN", branch_id=foreign_branch.id),
                membership=member,
                db=db,
            )
        assert error.value.status_code == 404
    await engine.dispose()
