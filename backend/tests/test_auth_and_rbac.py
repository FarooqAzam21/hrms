import asyncio

from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.core.security import hash_password
from app.models import Membership, Organization, Permission, Role, RolePermission, User, UserRole


def register(client, email="owner@example.com", password="a-very-long-test-password"):
    return client.post("/api/v1/auth/register", json={
        "email": email, "full_name": "Test Owner", "password": password, "organization_name": "Owner Org",
    })


def auth_headers(session, organization_id=None):
    headers = {"Authorization": f"Bearer {session['access_token']}"}
    if organization_id:
        headers["X-Organization-ID"] = str(organization_id)
    return headers


def seed_member_and_organization(client, email, name, *, make_owner=False):
    engine_url = client.app.state.test_database_url
    engine = create_async_engine(engine_url, connect_args=getattr(client.app.state, "test_database_connect_args", {}), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def seed():
        async with factory() as db:
            user = User(email=email, full_name=name, password_hash=hash_password("member-test-password-123"))
            org = Organization(name=f"{name} Org", slug=f"{name.lower()}-org")
            db.add_all([user, org])
            await db.flush()
            membership = Membership(user_id=user.id, organization_id=org.id)
            db.add(membership)
            if make_owner:
                role = Role(organization_id=org.id, name="Viewer")
                db.add(role)
                await db.flush()
                db.add(UserRole(membership_id=membership.id, role_id=role.id))
            else:
                role = None
            await db.commit()
            return user.id, org.id, membership.id, role.id if role else None

    result = asyncio.run(seed())
    asyncio.run(engine.dispose())
    return result


def test_registration_login_invalid_credentials_and_cookie_security(client):
    response = register(client)
    assert response.status_code == 201
    payload = response.json()
    assert "refresh_token" not in payload
    assert "password_hash" not in payload["user"]
    refresh_cookie = response.cookies.get("peopleops_refresh")
    assert refresh_cookie
    cookie_headers = response.headers.get_list("set-cookie")
    assert any("peopleops_refresh=" in value and "httponly" in value.lower() and "path=/api/v1/auth" in value.lower() for value in cookie_headers)
    assert client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": "wrong-password"}).status_code == 401
    login = client.post("/api/v1/auth/login", json={"email": "owner@example.com", "password": "a-very-long-test-password"})
    assert login.status_code == 200
    assert login.json()["user"]["email"] == "owner@example.com"


def test_refresh_rotation_csrf_and_reuse_detection(client):
    register(client)
    original_refresh = client.cookies.get("peopleops_refresh")
    csrf = client.cookies.get("peopleops_csrf")
    rejected = client.post("/api/v1/auth/refresh")
    assert rejected.status_code == 403

    rotated = client.post("/api/v1/auth/refresh", headers={"X-CSRF-Token": csrf})
    assert rotated.status_code == 200
    assert rotated.json()["access_token"] != ""
    rotated_refresh = client.cookies.get("peopleops_refresh")
    rotated_csrf = client.cookies.get("peopleops_csrf")
    assert rotated_refresh != original_refresh

    client.cookies.set("peopleops_refresh", original_refresh, path="/api/v1/auth")
    replay = client.post("/api/v1/auth/refresh", headers={"X-CSRF-Token": rotated_csrf})
    assert replay.status_code == 401
    assert replay.json()["detail"]["code"] == "refresh_reuse_detected"
    client.cookies.set("peopleops_refresh", rotated_refresh, path="/api/v1/auth")
    client.cookies.set("peopleops_csrf", rotated_csrf, path="/")
    after_reuse = client.post("/api/v1/auth/refresh", headers={"X-CSRF-Token": rotated_csrf})
    assert after_reuse.status_code == 401


def test_logout_revokes_cookie_session(client):
    register(client)
    csrf = client.cookies.get("peopleops_csrf")
    old_refresh = client.cookies.get("peopleops_refresh")
    logout = client.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf})
    assert logout.status_code == 204
    client.cookies.set("peopleops_csrf", csrf, path="/")
    client.cookies.set("peopleops_refresh", old_refresh, path="/api/v1/auth")
    assert client.post("/api/v1/auth/refresh", headers={"X-CSRF-Token": csrf}).status_code == 401


def test_organizations_can_be_listed_and_switched_only_with_membership(client):
    session = register(client).json()
    owner = session["user"]
    _, second_org_id, _, _ = seed_member_and_organization(client, "second@example.com", "Second")
    # Add the authenticated user as a member of the second tenant with a tenant-owned role.
    engine = create_async_engine(client.app.state.test_database_url, connect_args=getattr(client.app.state, "test_database_connect_args", {}), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def add_membership():
        async with factory() as db:
            user = await db.scalar(select(User).where(User.email == owner["email"]))
            member = Membership(user_id=user.id, organization_id=second_org_id)
            role = Role(organization_id=second_org_id, name="Second Tenant Reader")
            db.add_all([member, role]); await db.flush()
            db.add(UserRole(membership_id=member.id, role_id=role.id))
            read_permission = await db.scalar(select(Permission).where(Permission.key == "organization.read"))
            db.add(RolePermission(role_id=role.id, permission_id=read_permission.id))
            await db.commit()
    asyncio.run(add_membership()); asyncio.run(engine.dispose())

    owner_headers = auth_headers(session)
    contexts = client.get("/api/v1/organizations", headers=owner_headers).json()
    assert len(contexts) == 2
    assert client.get("/api/v1/branches", headers=owner_headers).status_code == 400
    switched = client.post(f"/api/v1/organizations/{second_org_id}/switch", headers=owner_headers)
    assert switched.status_code == 200
    assert switched.json()["roles"] == ["Second Tenant Reader"]
    selected_profile = client.get("/api/v1/organizations/me", headers={**owner_headers, "X-Organization-ID": str(second_org_id)})
    assert selected_profile.status_code == 200
    assert selected_profile.json()["name"] == "Second Org"
    import uuid
    outsider = client.post(f"/api/v1/organizations/{uuid.uuid4()}/switch", headers=owner_headers)
    assert outsider.status_code == 404


def test_member_without_permission_cannot_manage_roles_or_organization(client):
    assert client.get("/api/v1/users/me").status_code == 401
    session = register(client).json()
    _, _, _, _ = seed_member_and_organization(client, "staff@example.com", "Staff")
    # Add staff to the owner organization without granting a role.
    engine = create_async_engine(client.app.state.test_database_url, connect_args=getattr(client.app.state, "test_database_connect_args", {}), poolclass=NullPool)
    factory = async_sessionmaker(engine, expire_on_commit=False)

    async def add_staff_membership():
        async with factory() as db:
            staff = await db.scalar(select(User).where(User.email == "staff@example.com"))
            organization = await db.scalar(select(Organization).where(Organization.slug.like("owner-org-%")))
            db.add(Membership(user_id=staff.id, organization_id=organization.id))
            await db.commit()
    asyncio.run(add_staff_membership()); asyncio.run(engine.dispose())

    login = client.post("/api/v1/auth/login", json={"email": "staff@example.com", "password": "member-test-password-123"}).json()
    headers = auth_headers(login)
    organization_id = client.get("/api/v1/organizations", headers=auth_headers(session)).json()[0]["id"]
    headers["X-Organization-ID"] = str(organization_id)
    assert client.post("/api/v1/roles", json={"name": "Unauthorized"}, headers=headers).status_code == 403
    assert client.post("/api/v1/branches", json={"name": "HQ", "code": "HQ"}, headers=headers).status_code == 403
    assert client.get("/api/v1/organizations/me", headers=headers).status_code == 403


def test_authorized_role_creation_and_permission_assignment(client):
    session = register(client).json()
    headers = auth_headers(session)
    organization_id = client.get("/api/v1/organizations", headers=headers).json()[0]["id"]
    headers["X-Organization-ID"] = str(organization_id)
    created = client.post("/api/v1/roles", json={"name": "Department Manager"}, headers=headers)
    assert created.status_code == 201
    permissions = client.get("/api/v1/permissions", headers=headers).json()
    manage_structure = next(item for item in permissions if item["key"] == "structure.manage")
    assigned = client.put(f"/api/v1/roles/{created.json()['id']}/permissions",
                          json={"permission_ids": [manage_structure["id"]]}, headers=headers)
    assert assigned.status_code == 200
    listed = client.get("/api/v1/roles", headers=headers).json()
    created_role = next(item for item in listed if item["id"] == created.json()["id"])
    assert created_role["permission_ids"] == [manage_structure["id"]]
    owner_role = next(item for item in listed if item["is_system"])
    locked = client.put(f"/api/v1/roles/{owner_role['id']}/permissions",
                        json={"permission_ids": []}, headers=headers)
    assert locked.status_code == 409


def test_cross_tenant_role_and_membership_assignment_are_rejected(client):
    session = register(client).json()
    _, foreign_org, foreign_membership, foreign_role_id = seed_member_and_organization(client, "foreign@example.com", "Foreign", make_owner=True)
    headers = auth_headers(session)
    my_org = client.get("/api/v1/organizations", headers=headers).json()[0]["id"]
    headers["X-Organization-ID"] = str(my_org)
    permissions = client.get("/api/v1/permissions", headers=headers).json()
    denied_role = client.put(f"/api/v1/roles/{foreign_role_id}/permissions", json={"permission_ids": [permissions[0]["id"]]}, headers=headers)
    assert denied_role.status_code == 404
    denied_membership = client.put(f"/api/v1/memberships/{foreign_membership}/roles", json={"role_ids": [str(foreign_role_id)]}, headers=headers)
    assert denied_membership.status_code == 404
    assert client.post(f"/api/v1/organizations/{foreign_org}/switch", headers=auth_headers(session)).status_code == 404
