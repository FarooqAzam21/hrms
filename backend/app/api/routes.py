import secrets
import uuid
from datetime import datetime, timedelta, timezone
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from app.api.deps import active_membership, current_user, require_permission
from app.core.config import settings
from app.core.security import create_access_token, create_csrf_token, hash_password, hash_token, verify_csrf_token, verify_password
from app.database.session import get_db
from app.models import AuditLog, Branch, Department, Designation, Membership, Organization, Permission, RefreshToken, Role, RolePermission, User, UserRole
from app.schemas.auth import BranchCreate, DepartmentCreate, DesignationCreate, LoginRequest, OrganizationContext, PermissionIds, RegisterRequest, RoleCreate, RoleIds, TokenResponse, UserResponse

router = APIRouter()

def set_auth_cookies(response: Response, refresh: str) -> None:
    response.set_cookie("peopleops_refresh", refresh, max_age=settings.jwt_refresh_days * 86400,
                        httponly=True, secure=settings.auth_cookie_secure, samesite=settings.auth_cookie_samesite,
                        path="/api/v1/auth")
    response.set_cookie("peopleops_csrf", create_csrf_token(), max_age=settings.jwt_refresh_days * 86400,
                        httponly=False, secure=settings.auth_cookie_secure, samesite=settings.auth_cookie_samesite,
                        path="/")

def clear_auth_cookies(response: Response) -> None:
    response.delete_cookie("peopleops_refresh", path="/api/v1/auth", secure=settings.auth_cookie_secure,
                           httponly=True, samesite=settings.auth_cookie_samesite)
    response.delete_cookie("peopleops_csrf", path="/", secure=settings.auth_cookie_secure,
                           httponly=False, samesite=settings.auth_cookie_samesite)

def require_csrf(request: Request, csrf_header: str | None) -> None:
    if not verify_csrf_token(request.cookies.get("peopleops_csrf"), csrf_header):
        raise HTTPException(403, detail={"code": "csrf_failed", "message": "CSRF validation failed"})

def refresh_error(code: str, message: str) -> JSONResponse:
    response = JSONResponse(status_code=401, content={"detail": {"code": code, "message": message}})
    clear_auth_cookies(response)
    return response

async def issue_tokens(db: AsyncSession, user: User, response: Response) -> TokenResponse:
    refresh = secrets.token_urlsafe(48)
    db.add(RefreshToken(user_id=user.id, token_hash=hash_token(refresh), expires_at=datetime.now(timezone.utc) + timedelta(days=settings.jwt_refresh_days)))
    await db.commit()
    set_auth_cookies(response, refresh)
    return TokenResponse(access_token=create_access_token(str(user.id)), user=user)

@router.get("/health")
async def health(): return {"status": "ok"}

@router.post("/auth/register", response_model=TokenResponse, status_code=201)
async def register(payload: RegisterRequest, response: Response, db: AsyncSession = Depends(get_db)):
    slug = "".join(c.lower() if c.isalnum() else "-" for c in payload.organization_name).strip("-")[:80]
    user = User(email=payload.email.lower(), full_name=payload.full_name, password_hash=hash_password(payload.password))
    org = Organization(name=payload.organization_name, slug=f"{slug}-{uuid.uuid4().hex[:6]}")
    try:
        db.add_all([user, org]); await db.flush()
        membership = Membership(user_id=user.id, organization_id=org.id)
        owner = Role(organization_id=org.id, name="Organization Owner", is_system=True)
        db.add_all([membership, owner]); await db.flush()
        db.add(UserRole(membership_id=membership.id, role_id=owner.id))
        for key, description in [("organization.read", "View organization profile"), ("organization.manage", "Manage organization settings"), ("structure.read", "View company structure"), ("structure.manage", "Manage branches, departments, and designations"),
                                 ("employees.view", "View employee profiles and directory"), ("employees.create", "Create employee records"),
                                 ("employees.update", "Update employee records and history"), ("employees.archive", "Archive employee records"),
                                 ("employees.documents.view", "View employee documents"), ("employees.documents.upload", "Upload employee documents"),
                                 ("employees.documents.delete", "Delete employee documents"), ("employees.history.view", "View employee history"),
                                 ("employees.import", "Import employees"), ("employees.export", "Export employee records"),
                                 ("attendance.view", "View attendance records and reports"), ("attendance.check_in", "Record personal attendance check-in"),
                                 ("attendance.check_out", "Record personal attendance check-out"), ("attendance.manage", "Manage attendance records"),
                                 ("attendance.correct", "Request or manage attendance corrections"), ("attendance.approve", "Approve attendance corrections"),
                                 ("attendance.policy.manage", "Manage attendance policies"), ("shifts.view", "View shifts and assignments"),
                                 ("shifts.create", "Create shifts"), ("shifts.update", "Update shifts"), ("shifts.assign", "Assign shifts"),
                                 ("leave.view", "View leave and leave balances"), ("leave.apply", "Apply for leave"),
                                 ("leave.cancel", "Cancel leave requests"), ("leave.approve", "Approve leave requests"),
                                 ("leave.manage", "Manage leave types and requests"), ("leave.balance.adjust", "Adjust employee leave balances"),
                                 ("leave.policy.manage", "Manage leave policies"), ("overtime.view", "View overtime records"),
                                 ("overtime.apply", "Apply for overtime"), ("overtime.approve", "Approve overtime requests"),
                                 ("overtime.manage", "Manage overtime records and policies"),
                                 ("payroll.read", "View payroll runs and reports"),
                                 ("payroll.manage", "Configure payroll calendars and calculate payroll"),
                                 ("payroll.salary.manage", "Manage salary structures and employee salary assignments"),
                                 ("payroll.tax.manage", "Configure payroll tax rules"),
                                 ("payroll.statutory.manage", "Configure statutory contributions and minimum wages"),
                                 ("payroll.approve", "Approve payroll runs"), ("payroll.finalize", "Finalize approved payroll runs"),
                                 ("payroll.correct", "Create audited payroll corrections and reversals"),
                                 ("payroll.loan.manage", "Manage employee loans and advances"),
                                 ("payroll.reimbursement.manage", "Review and approve reimbursements"),
                                 ("payroll.reimbursement.submit", "Submit employee expense reimbursements"),
                                 ("payroll.payslip.self", "View personal payslips")]:
            permission = await db.scalar(select(Permission).where(Permission.key == key))
            if permission is None:
                permission = Permission(key=key, description=description)
                db.add(permission); await db.flush()
            db.add(RolePermission(role_id=owner.id, permission_id=permission.id))
        db.add(AuditLog(organization_id=org.id, actor_user_id=user.id, action="organization.registered", resource_type="organization", resource_id=str(org.id)))
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, detail={"code": "account_exists", "message": "An account with this email already exists"})
    return await issue_tokens(db, user, response)

@router.post("/auth/login", response_model=TokenResponse)
async def login(payload: LoginRequest, response: Response, db: AsyncSession = Depends(get_db)):
    user = await db.scalar(select(User).where(User.email == payload.email.lower()))
    if not user or user.status != "active" or not verify_password(payload.password, user.password_hash):
        raise HTTPException(401, detail={"code": "invalid_credentials", "message": "Email or password is incorrect"})
    return await issue_tokens(db, user, response)

@router.post("/auth/refresh", response_model=TokenResponse)
async def refresh_token(request: Request, response: Response, csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"), db: AsyncSession = Depends(get_db)):
    require_csrf(request, csrf_header)
    raw = request.cookies.get("peopleops_refresh", "")
    record = await db.scalar(select(RefreshToken).where(RefreshToken.token_hash == hash_token(raw)).with_for_update())
    now = datetime.now(timezone.utc)
    if not record: return refresh_error("invalid_refresh_token", "Refresh token is invalid or expired")
    if record.revoked_at is not None:
        await db.execute(update(RefreshToken).where(RefreshToken.user_id == record.user_id, RefreshToken.revoked_at.is_(None)).values(revoked_at=now))
        await db.commit()
        return refresh_error("refresh_reuse_detected", "Session reuse detected; sign in again")
    expires_at = record.expires_at
    if expires_at.tzinfo is None:
        expires_at = expires_at.replace(tzinfo=timezone.utc)
    if expires_at <= now:
        record.revoked_at = now
        await db.commit()
        return refresh_error("invalid_refresh_token", "Refresh token is invalid or expired")
    record.revoked_at = now
    user = await db.get(User, record.user_id)
    if not user or user.status != "active":
        await db.commit()
        return refresh_error("invalid_refresh_token", "Refresh token is invalid or expired")
    next_refresh = secrets.token_urlsafe(48)
    db.add(RefreshToken(user_id=user.id, token_hash=hash_token(next_refresh), expires_at=now + timedelta(days=settings.jwt_refresh_days)))
    await db.commit()
    set_auth_cookies(response, next_refresh)
    return TokenResponse(access_token=create_access_token(str(user.id)), user=user)

@router.post("/auth/logout", status_code=204)
async def logout(request: Request, response: Response, csrf_header: str | None = Header(default=None, alias="X-CSRF-Token"), db: AsyncSession = Depends(get_db)):
    require_csrf(request, csrf_header)
    raw = request.cookies.get("peopleops_refresh", "")
    record = await db.scalar(select(RefreshToken).where(RefreshToken.token_hash == hash_token(raw), RefreshToken.revoked_at.is_(None)))
    if record: record.revoked_at = datetime.now(timezone.utc); await db.commit()
    clear_auth_cookies(response)
    response.status_code = 204
    return response

@router.get("/users/me", response_model=UserResponse)
async def me(user: User = Depends(current_user)): return user

@router.get("/organizations", response_model=list[OrganizationContext])
async def list_organizations(user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    rows = await db.execute(select(Membership, Organization).join(Organization, Organization.id == Membership.organization_id)
                            .where(Membership.user_id == user.id, Membership.status == "active", Organization.status == "active", Organization.deleted_at.is_(None))
                            .order_by(Organization.name))
    result = []
    for membership, organization in rows:
        assigned_roles = list((await db.scalars(select(Role).join(UserRole, UserRole.role_id == Role.id)
                                                  .where(UserRole.membership_id == membership.id, Role.organization_id == organization.id))).all())
        role_ids = [role.id for role in assigned_roles]
        permission_keys = list((await db.scalars(select(Permission.key).join(RolePermission, RolePermission.permission_id == Permission.id)
                                                 .where(RolePermission.role_id.in_(role_ids)))).all()) if role_ids else []
        result.append(OrganizationContext(id=organization.id, name=organization.name, slug=organization.slug,
                                          status=organization.status, membership_id=membership.id,
                                          roles=[role.name for role in assigned_roles], permissions=sorted(set(permission_keys))))
    return result

@router.post("/organizations/{organization_id}/switch", response_model=OrganizationContext)
async def switch_organization(organization_id: uuid.UUID, user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    membership = await db.scalar(select(Membership).join(Organization, Organization.id == Membership.organization_id)
                                  .where(Membership.user_id == user.id, Membership.organization_id == organization_id,
                                         Membership.status == "active", Organization.status == "active", Organization.deleted_at.is_(None)))
    if not membership:
        raise HTTPException(404, detail={"code": "organization_not_found", "message": "Organization not found or access denied"})
    organization = await db.get(Organization, organization_id)
    assigned_roles = list((await db.scalars(select(Role).join(UserRole, UserRole.role_id == Role.id)
                                              .where(UserRole.membership_id == membership.id, Role.organization_id == organization_id))).all())
    role_ids = [role.id for role in assigned_roles]
    permission_keys = list((await db.scalars(select(Permission.key).join(RolePermission, RolePermission.permission_id == Permission.id)
                                             .where(RolePermission.role_id.in_(role_ids)))).all()) if role_ids else []
    return OrganizationContext(id=organization.id, name=organization.name, slug=organization.slug, status=organization.status,
                               membership_id=membership.id, roles=[role.name for role in assigned_roles],
                               permissions=sorted(set(permission_keys)))

@router.get("/organizations/me")
async def organization_me(membership: Membership = Depends(require_permission("organization.read")), db: AsyncSession = Depends(get_db)):
    org = await db.get(Organization, membership.organization_id)
    return {"id": org.id, "name": org.name, "slug": org.slug, "status": org.status}

@router.get("/branches")
async def branches(membership: Membership = Depends(require_permission("structure.read")), db: AsyncSession = Depends(get_db)):
    return (await db.scalars(select(Branch).where(Branch.organization_id == membership.organization_id).order_by(Branch.name))).all()

@router.post("/branches", status_code=201)
async def create_branch(payload: BranchCreate, membership: Membership = Depends(require_permission("structure.manage")), db: AsyncSession = Depends(get_db)):
    item = Branch(organization_id=membership.organization_id, name=payload.name, code=payload.code, address=payload.address)
    db.add(item); await db.commit(); await db.refresh(item); return item

@router.get("/departments")
async def departments(membership: Membership = Depends(require_permission("structure.read")), db: AsyncSession = Depends(get_db)):
    return (await db.scalars(select(Department).where(Department.organization_id == membership.organization_id).order_by(Department.name))).all()

@router.post("/departments", status_code=201)
async def create_department(payload: DepartmentCreate, membership: Membership = Depends(require_permission("structure.manage")), db: AsyncSession = Depends(get_db)):
    branch_id = payload.branch_id
    if branch_id and not await db.scalar(select(Branch.id).where(Branch.id == branch_id, Branch.organization_id == membership.organization_id)):
        raise HTTPException(404, detail={"code": "not_found", "message": "Branch not found"})
    item = Department(organization_id=membership.organization_id, name=payload.name, code=payload.code, branch_id=branch_id)
    db.add(item); await db.commit(); await db.refresh(item); return item

@router.get("/designations")
async def designations(membership: Membership = Depends(require_permission("structure.read")), db: AsyncSession = Depends(get_db)):
    return (await db.scalars(select(Designation).where(Designation.organization_id == membership.organization_id).order_by(Designation.title))).all()

@router.post("/designations", status_code=201)
async def create_designation(payload: DesignationCreate, membership: Membership = Depends(require_permission("structure.manage")), db: AsyncSession = Depends(get_db)):
    item = Designation(organization_id=membership.organization_id, title=payload.title, code=payload.code)
    db.add(item); await db.commit(); await db.refresh(item); return item

@router.get("/memberships")
async def memberships(membership: Membership = Depends(require_permission("organization.read")), db: AsyncSession = Depends(get_db)):
    rows = await db.execute(select(Membership, User.email, User.full_name).join(User, User.id == Membership.user_id).where(Membership.organization_id == membership.organization_id))
    result = []
    for item, email, name in rows:
        role_ids = list((await db.scalars(select(UserRole.role_id).where(UserRole.membership_id == item.id))).all())
        result.append({"id": item.id, "user_id": item.user_id, "email": email, "full_name": name,
                       "status": item.status, "role_ids": role_ids})
    return result

@router.get("/roles")
async def roles(membership: Membership = Depends(require_permission("organization.read")), db: AsyncSession = Depends(get_db)):
    items = list((await db.scalars(select(Role).where(Role.organization_id == membership.organization_id).order_by(Role.name))).all())
    result = []
    for item in items:
        permission_ids = list((await db.scalars(select(RolePermission.permission_id).where(RolePermission.role_id == item.id))).all())
        result.append({"id": item.id, "organization_id": item.organization_id, "name": item.name,
                       "is_system": item.is_system, "created_at": item.created_at, "permission_ids": permission_ids})
    return result

@router.post("/roles", status_code=201)
async def create_role(payload: RoleCreate, membership: Membership = Depends(require_permission("organization.manage")), db: AsyncSession = Depends(get_db)):
    name = payload.name
    item = Role(organization_id=membership.organization_id, name=name, is_system=False)
    db.add(item)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        raise HTTPException(409, detail={"code": "role_exists", "message": "A role with this name already exists"})
    await db.refresh(item)
    return item

@router.get("/permissions")
async def permissions(membership: Membership = Depends(require_permission("organization.read")), db: AsyncSession = Depends(get_db)):
    return (await db.scalars(select(Permission).order_by(Permission.key))).all()

@router.put("/roles/{role_id}/permissions")
async def set_role_permissions(role_id: uuid.UUID, payload: PermissionIds, membership: Membership = Depends(require_permission("organization.manage")), db: AsyncSession = Depends(get_db)):
    role = await db.scalar(select(Role).where(Role.id == role_id, Role.organization_id == membership.organization_id))
    if not role:
        raise HTTPException(404, detail={"code": "not_found", "message": "Role not found"})
    if role.is_system:
        raise HTTPException(409, detail={"code": "system_role_locked", "message": "System role permissions cannot be changed"})
    parsed = payload.permission_ids
    found = list((await db.scalars(select(Permission).where(Permission.id.in_(parsed)))).all()) if parsed else []
    if len(found) != len(set(parsed)):
        raise HTTPException(422, detail={"code": "invalid_permissions", "message": "One or more permissions do not exist"})
    await db.execute(delete(RolePermission).where(RolePermission.role_id == role.id))
    db.add_all([RolePermission(role_id=role.id, permission_id=p.id) for p in found])
    await db.commit()
    return {"role_id": role.id, "permission_ids": [p.id for p in found]}

@router.put("/memberships/{membership_id}/roles")
async def set_membership_roles(membership_id: uuid.UUID, payload: RoleIds, membership: Membership = Depends(require_permission("organization.manage")), db: AsyncSession = Depends(get_db)):
    target = await db.scalar(select(Membership).where(Membership.id == membership_id, Membership.organization_id == membership.organization_id))
    if not target:
        raise HTTPException(404, detail={"code": "not_found", "message": "Membership not found"})
    parsed = payload.role_ids
    found = list((await db.scalars(select(Role).where(Role.id.in_(parsed), Role.organization_id == membership.organization_id))).all()) if parsed else []
    if len(found) != len(set(parsed)):
        raise HTTPException(422, detail={"code": "invalid_roles", "message": "One or more roles do not belong to this organization"})
    await db.execute(delete(UserRole).where(UserRole.membership_id == target.id))
    db.add_all([UserRole(membership_id=target.id, role_id=role.id) for role in found])
    await db.commit()
    return {"membership_id": target.id, "role_ids": [role.id for role in found]}
