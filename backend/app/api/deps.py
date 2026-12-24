import uuid
from fastapi import Depends, Header, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from jose import JWTError, jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.config import settings
from app.database.session import get_db
from app.models import Membership, Organization, Permission, RolePermission, User, UserRole

bearer = HTTPBearer(auto_error=False)

async def current_user(credentials: HTTPAuthorizationCredentials | None = Depends(bearer), db: AsyncSession = Depends(get_db)) -> User:
    unauthorized = HTTPException(401, detail={"code": "unauthorized", "message": "Valid access token required"}, headers={"WWW-Authenticate": "Bearer"})
    if not credentials: raise unauthorized
    try:
        payload = jwt.decode(credentials.credentials, settings.jwt_secret_key, algorithms=["HS256"])
        if payload.get("type") != "access": raise unauthorized
        user_id = uuid.UUID(payload["sub"])
    except (JWTError, ValueError, KeyError): raise unauthorized
    user = await db.get(User, user_id)
    if not user or user.status != "active": raise unauthorized
    return user

async def active_membership(
    user: User = Depends(current_user),
    db: AsyncSession = Depends(get_db),
    organization_id: uuid.UUID | None = Header(default=None, alias="X-Organization-ID"),
) -> Membership:
    query = select(Membership).join(Organization, Organization.id == Membership.organization_id).where(
        Membership.user_id == user.id, Membership.status == "active", Organization.status == "active", Organization.deleted_at.is_(None))
    if organization_id:
        query = query.where(Membership.organization_id == organization_id)
    else:
        memberships = list((await db.scalars(query.order_by(Membership.created_at))).all())
        if len(memberships) > 1:
            raise HTTPException(400, detail={"code": "organization_selection_required", "message": "Select an organization first"})
        membership = memberships[0] if memberships else None
        if not membership:
            raise HTTPException(403, detail={"code": "membership_required", "message": "Active organization membership required"})
        return membership
    membership = await db.scalar(query)
    if not membership:
        raise HTTPException(404, detail={"code": "organization_not_found", "message": "Organization not found or access denied"})
    return membership

def require_permission(permission_key: str):
    async def check(membership: Membership = Depends(active_membership), db: AsyncSession = Depends(get_db)):
        granted = await db.scalar(select(UserRole.id).join(RolePermission, RolePermission.role_id == UserRole.role_id)
                                  .join(Permission, Permission.id == RolePermission.permission_id)
                                  .where(UserRole.membership_id == membership.id, Permission.key == permission_key))
        if not granted:
            raise HTTPException(403, detail={"code": "permission_denied", "message": "You do not have permission to perform this action"})
        return membership
    return check
