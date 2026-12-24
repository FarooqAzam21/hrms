import csv
import io
import mimetypes
import uuid
from datetime import date, datetime, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import FileResponse, StreamingResponse
from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import active_membership, current_user, require_permission
from app.database.session import get_db
from app.models import (AuditLog, Branch, Department, Designation, Employee, EmployeeAddress,
                        EmployeeCustomField, EmployeeDocument, EmployeeEmergencyContact,
                        EmployeeEmploymentHistory, EmployeeImportJob, Membership, Organization,
                        OrganizationSetting, Permission, RolePermission, User, UserRole)
from app.schemas.employee import (AddressCreate, CustomFieldCreate, EmployeeCreate, EmployeeOut,
                                  EmployeeBulkIds, EmployeeUpdate, EmergencyContactCreate, HistoryCreate)

router = APIRouter(prefix="/employees", tags=["employees"])
MAX_DOCUMENT_BYTES = 10 * 1024 * 1024
MAX_IMPORT_BYTES = 5 * 1024 * 1024
ALLOWED_DOCUMENTS = {".pdf", ".png", ".jpg", ".jpeg"}


def problem(status: int, code: str, message: str):
    raise HTTPException(status, detail={"code": code, "message": message})


async def scoped_employee(db: AsyncSession, organization_id: uuid.UUID, employee_id: uuid.UUID) -> Employee:
    employee = await db.scalar(select(Employee).where(Employee.id == employee_id,
                                                       Employee.organization_id == organization_id))
    if not employee:
        problem(404, "employee_not_found", "Employee not found")
    return employee


async def validate_assignments(db: AsyncSession, organization_id: uuid.UUID, values: dict,
                               employee_id: uuid.UUID | None = None):
    for field, model, label in (("branch_id", Branch, "Branch"), ("department_id", Department, "Department"),
                                ("designation_id", Designation, "Designation")):
        key = values.get(field)
        if key is not None and not await db.scalar(select(model.id).where(model.id == key,
                                                                          model.organization_id == organization_id)):
            problem(422, "invalid_assignment", f"{label} does not belong to this organization")
    if values.get("department_id") is not None and values.get("branch_id") is not None:
        department = await db.scalar(select(Department).where(Department.id == values["department_id"],
                                                              Department.organization_id == organization_id))
        if department and department.branch_id and department.branch_id != values["branch_id"]:
            problem(422, "department_branch_mismatch", "Department is assigned to a different branch")
    user_id = values.get("user_id")
    if user_id is not None:
        member = await db.scalar(select(Membership.id).where(Membership.organization_id == organization_id,
                                                              Membership.user_id == user_id,
                                                              Membership.status == "active"))
        if not member:
            problem(422, "invalid_user", "Linked user must have an active membership in this organization")
    manager_id = values.get("reporting_manager_id")
    if manager_id is not None:
        await db.execute(select(Organization.id).where(Organization.id == organization_id).with_for_update())
        if manager_id == employee_id:
            problem(422, "invalid_manager", "An employee cannot report to themselves")
        manager = await db.scalar(select(Employee).where(Employee.id == manager_id,
                                                          Employee.organization_id == organization_id,
                                                          Employee.archived_at.is_(None)))
        if not manager:
            problem(422, "invalid_manager", "Reporting manager must be an active employee in this organization")
        seen = {employee_id} if employee_id else set()
        current = manager
        while current is not None:
            if current.id in seen:
                problem(422, "reporting_cycle", "Reporting manager assignment would create a cycle")
            seen.add(current.id)
            current = await db.scalar(select(Employee).where(Employee.id == current.reporting_manager_id,
                                                               Employee.organization_id == organization_id)) if current.reporting_manager_id else None


async def next_employee_number(db: AsyncSession, organization_id: uuid.UUID) -> str:
    # The organization row serializes number allocation on PostgreSQL. The unique constraint
    # remains the final guard if two callers race on a database without row-level locks.
    await db.execute(select(Organization.id).where(Organization.id == organization_id).with_for_update())
    setting = await db.scalar(select(OrganizationSetting).where(OrganizationSetting.organization_id == organization_id,
                                                                 OrganizationSetting.key == "employee_number_sequence").with_for_update())
    current = int((setting.value or {}).get("next", 1)) if setting else 1
    while await db.scalar(select(Employee.id).where(Employee.organization_id == organization_id,
                                                     func.upper(Employee.employee_number) == f"EMP-{current:06d}")):
        current += 1
    if setting:
        setting.value = {"next": current + 1}
    else:
        setting = OrganizationSetting(organization_id=organization_id, key="employee_number_sequence", value={"next": current + 1})
        db.add(setting)
    return f"EMP-{current:06d}"


async def validate_custom_values(db: AsyncSession, organization_id: uuid.UUID, values: dict):
    fields = list((await db.scalars(select(EmployeeCustomField).where(EmployeeCustomField.organization_id == organization_id,
                                                                        EmployeeCustomField.is_active.is_(True)))).all())
    definitions = {field.key: field for field in fields}
    unknown = set(values) - set(definitions)
    if unknown:
        problem(422, "invalid_custom_fields", "Unknown custom employee field")
    for key, definition in definitions.items():
        value = values.get(key)
        if definition.required and (value is None or value == ""):
            problem(422, "required_custom_field", f"{definition.label} is required")
        if value is None or value == "":
            continue
        valid = ((definition.data_type == "text" and isinstance(value, str)) or
                 (definition.data_type == "number" and isinstance(value, (int, float)) and not isinstance(value, bool)) or
                 (definition.data_type == "boolean" and isinstance(value, bool)) or
                 (definition.data_type == "date" and isinstance(value, str) and _valid_date(value)) or
                 (definition.data_type == "select" and value in definition.options))
        if not valid:
            problem(422, "invalid_custom_value", f"Value for {definition.label} has the wrong type")


def _valid_date(value: str) -> bool:
    try:
        date.fromisoformat(value)
        return True
    except ValueError:
        return False


async def write_audit(db: AsyncSession, organization_id: uuid.UUID, actor: User, action: str,
                      resource_type: str, resource_id: uuid.UUID, details: dict | None = None):
    db.add(AuditLog(organization_id=organization_id, actor_user_id=actor.id, action=action,
                    resource_type=resource_type, resource_id=str(resource_id), details=details or {}))


@router.get("")
async def list_employees(q: str | None = None, status: str | None = None, employment_type: str | None = None,
                         branch_id: uuid.UUID | None = None, department_id: uuid.UUID | None = None,
                         designation_id: uuid.UUID | None = None, sort: str = "name", direction: str = "asc",
                         page: int = Query(1, ge=1), page_size: int = Query(25, ge=1, le=100),
                         membership=Depends(require_permission("employees.view")), db: AsyncSession = Depends(get_db)):
    query = select(Employee).where(Employee.organization_id == membership.organization_id,
                                    Employee.archived_at.is_(None))
    if q:
        term = f"%{q.strip()}%"
        query = query.where(or_(Employee.first_name.ilike(term), Employee.middle_name.ilike(term),
                                Employee.last_name.ilike(term), Employee.employee_number.ilike(term),
                                Employee.personal_email.ilike(term)))
    if status: query = query.where(Employee.employment_status == status)
    if employment_type: query = query.where(Employee.employment_type == employment_type)
    if branch_id: query = query.where(Employee.branch_id == branch_id)
    if department_id: query = query.where(Employee.department_id == department_id)
    if designation_id: query = query.where(Employee.designation_id == designation_id)
    columns = {"name": Employee.last_name, "employee_number": Employee.employee_number,
               "joining_date": Employee.joining_date, "status": Employee.employment_status}
    ordering = columns.get(sort, Employee.last_name)
    query = query.order_by(ordering.desc() if direction.lower() == "desc" else ordering.asc(), Employee.id)
    count = await db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = list((await db.scalars(query.offset((page - 1) * page_size).limit(page_size))).all())
    branch_ids = {row.branch_id for row in rows if row.branch_id}
    department_ids = {row.department_id for row in rows if row.department_id}
    designation_ids = {row.designation_id for row in rows if row.designation_id}
    manager_ids = {row.reporting_manager_id for row in rows if row.reporting_manager_id}
    branches = {row.id: row.name for row in (await db.scalars(select(Branch).where(
        Branch.organization_id == membership.organization_id, Branch.id.in_(branch_ids)))).all()} if branch_ids else {}
    departments = {row.id: row.name for row in (await db.scalars(select(Department).where(
        Department.organization_id == membership.organization_id, Department.id.in_(department_ids)))).all()} if department_ids else {}
    designations = {row.id: row.title for row in (await db.scalars(select(Designation).where(
        Designation.organization_id == membership.organization_id, Designation.id.in_(designation_ids)))).all()} if designation_ids else {}
    managers = {row.id: f"{row.first_name} {row.last_name}" for row in (await db.scalars(select(Employee).where(
        Employee.organization_id == membership.organization_id, Employee.id.in_(manager_ids)))).all()} if manager_ids else {}
    items = []
    for row in rows:
        item = EmployeeOut.model_validate(row).model_dump()
        item.update(branch_name=branches.get(row.branch_id), department_name=departments.get(row.department_id),
                    designation_title=designations.get(row.designation_id), reporting_manager_name=managers.get(row.reporting_manager_id))
        items.append(item)
    return {"items": items, "total": count,
            "page": page, "page_size": page_size, "pages": (count + page_size - 1) // page_size}


@router.post("", response_model=EmployeeOut, status_code=201)
async def create_employee(payload: EmployeeCreate,
                          membership=Depends(require_permission("employees.create")),
                          user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    values = payload.model_dump()
    await validate_assignments(db, membership.organization_id, values)
    await validate_custom_values(db, membership.organization_id, values["custom_values"])
    number = values.pop("employee_number") or await next_employee_number(db, membership.organization_id)
    duplicate_number = await db.scalar(select(Employee.id).where(Employee.organization_id == membership.organization_id,
                                                                  func.upper(Employee.employee_number) == number.upper()))
    if duplicate_number:
        problem(409, "employee_number_exists", "Employee number already exists in this organization")
    item = Employee(organization_id=membership.organization_id, employee_number=number, **values)
    db.add(item)
    try:
        await db.flush()
        await write_audit(db, membership.organization_id, user, "employee.created", "employee", item.id,
                          {"employee_number": item.employee_number})
        await db.commit()
    except IntegrityError:
        await db.rollback()
        problem(409, "employee_number_exists", "Employee number already exists in this organization")
    await db.refresh(item)
    return item


@router.get("/export")
async def export_employees(q: str | None = None, membership=Depends(require_permission("employees.export")),
                           db: AsyncSession = Depends(get_db)):
    query = select(Employee).where(Employee.organization_id == membership.organization_id,
                                    Employee.archived_at.is_(None)).order_by(Employee.employee_number)
    if q:
        term = f"%{q.strip()}%"
        query = query.where(or_(Employee.first_name.ilike(term), Employee.last_name.ilike(term),
                                Employee.employee_number.ilike(term)))
    rows = list((await db.scalars(query.limit(10000))).all())
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["employee_number", "first_name", "middle_name", "last_name", "personal_email",
                     "phone_number", "joining_date", "employment_type", "employment_status"])
    for row in rows:
        safe = lambda value: f"'{value}" if isinstance(value, str) and value[:1] in {"=", "+", "-", "@", "\t", "\r"} else value
        writer.writerow([safe(row.employee_number), safe(row.first_name), safe(row.middle_name or ""), safe(row.last_name),
                         safe(row.personal_email or ""), safe(row.phone_number or ""), row.joining_date.isoformat(),
                         safe(row.employment_type), safe(row.employment_status)])
    return StreamingResponse(iter(["\ufeff" + output.getvalue()]), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": "attachment; filename=employees.csv"})


@router.get("/options")
async def employee_options(membership=Depends(active_membership), db: AsyncSession = Depends(get_db)):
    has_permission = await db.scalar(select(UserRole.id).join(RolePermission, RolePermission.role_id == UserRole.role_id)
                                     .join(Permission, Permission.id == RolePermission.permission_id)
                                     .where(UserRole.membership_id == membership.id,
                                            Permission.key.in_(["employees.view", "employees.create", "employees.update"])))
    if not has_permission:
        problem(403, "permission_denied", "You do not have permission to view employee assignment options")
    branches = (await db.scalars(select(Branch).where(Branch.organization_id == membership.organization_id,
                                                       Branch.is_active.is_(True)).order_by(Branch.name))).all()
    departments = (await db.scalars(select(Department).where(Department.organization_id == membership.organization_id)
                                    .order_by(Department.name))).all()
    designations = (await db.scalars(select(Designation).where(Designation.organization_id == membership.organization_id)
                                     .order_by(Designation.title))).all()
    managers = (await db.scalars(select(Employee).where(Employee.organization_id == membership.organization_id,
                                                         Employee.archived_at.is_(None)).order_by(Employee.last_name))).all()
    members = (await db.execute(select(Membership, User).join(User, User.id == Membership.user_id)
                                .where(Membership.organization_id == membership.organization_id,
                                       Membership.status == "active", User.status == "active")
                                .order_by(User.full_name))).all()
    custom_fields = (await db.scalars(select(EmployeeCustomField).where(
        EmployeeCustomField.organization_id == membership.organization_id,
        EmployeeCustomField.is_active.is_(True)).order_by(EmployeeCustomField.label))).all()
    return {"branches": branches, "departments": departments, "designations": designations,
            "managers": [{"id": item.id, "first_name": item.first_name, "last_name": item.last_name,
                          "employee_number": item.employee_number} for item in managers],
            "users": [{"id": member.user_id, "full_name": account.full_name, "email": account.email}
                      for member, account in members], "custom_fields": custom_fields}


@router.post("/bulk-archive")
async def bulk_archive(payload: EmployeeBulkIds,
                       membership=Depends(require_permission("employees.archive")),
                       user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    ids = set(payload.employee_ids)
    employees = list((await db.scalars(select(Employee).where(Employee.organization_id == membership.organization_id,
                                                               Employee.id.in_(ids), Employee.archived_at.is_(None)))).all())
    if len(employees) != len(ids):
        problem(404, "employee_not_found", "One or more employees were not found in this organization")
    now = datetime.now(timezone.utc)
    for item in employees:
        item.archived_at = now
        item.employment_status = "archived"
        db.add(EmployeeEmploymentHistory(organization_id=membership.organization_id, employee_id=item.id,
                                         change_type="archived", previous_value={}, new_value={"employment_status": "archived"},
                                         effective_date=date.today(), changed_by=user.id))
        await write_audit(db, membership.organization_id, user, "employee.archived", "employee", item.id,
                          {"bulk": True})
    await db.commit()
    return {"archived": len(employees)}


@router.get("/{employee_id:uuid}")
async def get_employee(employee_id: uuid.UUID, membership=Depends(require_permission("employees.view")),
                       db: AsyncSession = Depends(get_db)):
    item = await scoped_employee(db, membership.organization_id, employee_id)
    addresses = (await db.scalars(select(EmployeeAddress).where(EmployeeAddress.organization_id == membership.organization_id,
                                                                  EmployeeAddress.employee_id == item.id))).all()
    contacts = (await db.scalars(select(EmployeeEmergencyContact).where(EmployeeEmergencyContact.organization_id == membership.organization_id,
                                                                          EmployeeEmergencyContact.employee_id == item.id))).all()
    branch = await db.scalar(select(Branch).where(Branch.id == item.branch_id,
                                                   Branch.organization_id == membership.organization_id)) if item.branch_id else None
    department = await db.scalar(select(Department).where(Department.id == item.department_id,
                                                           Department.organization_id == membership.organization_id)) if item.department_id else None
    designation = await db.scalar(select(Designation).where(Designation.id == item.designation_id,
                                                             Designation.organization_id == membership.organization_id)) if item.designation_id else None
    manager = await db.scalar(select(Employee).where(Employee.id == item.reporting_manager_id,
                                                       Employee.organization_id == membership.organization_id)) if item.reporting_manager_id else None
    employee_data = EmployeeOut.model_validate(item).model_dump()
    employee_data.update(branch_name=branch.name if branch else None,
                         department_name=department.name if department else None,
                         designation_title=designation.title if designation else None,
                         reporting_manager_name=f"{manager.first_name} {manager.last_name}" if manager else None)
    return {"employee": employee_data, "addresses": addresses, "emergency_contacts": contacts}


@router.patch("/{employee_id:uuid}", response_model=EmployeeOut)
async def update_employee(employee_id: uuid.UUID, payload: EmployeeUpdate,
                          membership=Depends(require_permission("employees.update")), user: User = Depends(current_user),
                          db: AsyncSession = Depends(get_db)):
    item = await scoped_employee(db, membership.organization_id, employee_id)
    values = payload.model_dump(exclude_unset=True)
    reason = values.pop("change_reason", None)
    effective = values.pop("effective_date", None) or date.today()
    for required in ("employee_number", "first_name", "last_name", "joining_date", "employment_type", "employment_status"):
        if required in values and values[required] is None:
            problem(422, "required_field", f"{required} cannot be empty")
    await validate_assignments(db, membership.organization_id, values, employee_id=item.id)
    effective_department_id = values.get("department_id", item.department_id)
    effective_branch_id = values.get("branch_id", item.branch_id)
    if effective_department_id and effective_branch_id:
        department = await db.scalar(select(Department).where(Department.id == effective_department_id,
                                                              Department.organization_id == membership.organization_id))
        if department and department.branch_id and department.branch_id != effective_branch_id:
            problem(422, "department_branch_mismatch", "Department is assigned to a different branch")
    resulting_join_date = values.get("joining_date", item.joining_date)
    resulting_birth_date = values.get("date_of_birth", item.date_of_birth)
    resulting_probation_end = values.get("probation_end_date", item.probation_end_date)
    resulting_confirmation = values.get("confirmation_date", item.confirmation_date)
    if resulting_birth_date and resulting_birth_date >= date.today():
        problem(422, "invalid_employment_date", "Date of birth must be in the past")
    if resulting_probation_end and resulting_probation_end < resulting_join_date:
        problem(422, "invalid_employment_date", "Probation end date cannot be before joining date")
    if resulting_confirmation and resulting_confirmation < resulting_join_date:
        problem(422, "invalid_employment_date", "Confirmation date cannot be before joining date")
    if "custom_values" in values:
        await validate_custom_values(db, membership.organization_id, values["custom_values"] or {})
    changes = {}
    tracked = {"branch_id", "department_id", "designation_id", "reporting_manager_id", "employment_status", "employment_type"}
    for key, value in values.items():
        old = getattr(item, key)
        if old != value:
            setattr(item, key, value)
            if key in tracked:
                changes[key] = {"previous": str(old) if old is not None else None,
                                "new": str(value) if value is not None else None}
    if changes:
        db.add(EmployeeEmploymentHistory(organization_id=membership.organization_id, employee_id=item.id,
                                         change_type="employee.updated", previous_value={k: v["previous"] for k, v in changes.items()},
                                         new_value={k: v["new"] for k, v in changes.items()}, effective_date=effective,
                                         reason=reason, changed_by=user.id))
    await write_audit(db, membership.organization_id, user, "employee.updated", "employee", item.id,
                      {"changed_fields": sorted(values)})
    if values.get("employee_number"):
        duplicate_number = await db.scalar(select(Employee.id).where(Employee.organization_id == membership.organization_id,
                                                                      func.upper(Employee.employee_number) == values["employee_number"].upper(),
                                                                      Employee.id != item.id))
        if duplicate_number:
            problem(409, "employee_number_exists", "Employee number already exists in this organization")
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        problem(409, "employee_number_exists", "Employee number already exists in this organization")
    await db.refresh(item)
    return item


@router.post("/{employee_id:uuid}/archive", response_model=EmployeeOut)
async def archive_employee(employee_id: uuid.UUID, membership=Depends(require_permission("employees.archive")),
                           user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    item = await scoped_employee(db, membership.organization_id, employee_id)
    if item.archived_at is None:
        item.archived_at = datetime.now(timezone.utc)
        item.employment_status = "archived"
        db.add(EmployeeEmploymentHistory(organization_id=membership.organization_id, employee_id=item.id,
                                         change_type="archived", previous_value={}, new_value={"employment_status": "archived"},
                                         effective_date=date.today(), changed_by=user.id))
        await write_audit(db, membership.organization_id, user, "employee.archived", "employee", item.id)
        await db.commit()
        await db.refresh(item)
    return item


@router.post("/{employee_id:uuid}/reactivate", response_model=EmployeeOut)
async def reactivate_employee(employee_id: uuid.UUID, membership=Depends(require_permission("employees.update")),
                              user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    item = await scoped_employee(db, membership.organization_id, employee_id)
    if item.archived_at:
        item.archived_at = None
        item.employment_status = "active"
        db.add(EmployeeEmploymentHistory(organization_id=membership.organization_id, employee_id=item.id,
                                         change_type="reactivated", previous_value={"employment_status": "archived"},
                                         new_value={"employment_status": "active"}, effective_date=date.today(), changed_by=user.id))
        await write_audit(db, membership.organization_id, user, "employee.reactivated", "employee", item.id)
        await db.commit()
        await db.refresh(item)
    return item


@router.put("/{employee_id:uuid}/addresses")
async def upsert_address(employee_id: uuid.UUID, payload: AddressCreate,
                         membership=Depends(require_permission("employees.update")), db: AsyncSession = Depends(get_db)):
    await scoped_employee(db, membership.organization_id, employee_id)
    item = await db.scalar(select(EmployeeAddress).where(EmployeeAddress.organization_id == membership.organization_id,
                                                          EmployeeAddress.employee_id == employee_id,
                                                          EmployeeAddress.address_type == payload.address_type))
    if item is None:
        item = EmployeeAddress(organization_id=membership.organization_id, employee_id=employee_id, **payload.model_dump())
        db.add(item)
    else:
        for key, value in payload.model_dump().items(): setattr(item, key, value)
    await db.commit()
    await db.refresh(item)
    return item


@router.post("/{employee_id:uuid}/emergency-contacts", status_code=201)
async def add_emergency_contact(employee_id: uuid.UUID, payload: EmergencyContactCreate,
                                membership=Depends(require_permission("employees.update")), db: AsyncSession = Depends(get_db)):
    await scoped_employee(db, membership.organization_id, employee_id)
    item = EmployeeEmergencyContact(organization_id=membership.organization_id, employee_id=employee_id, **payload.model_dump())
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return item


@router.get("/{employee_id:uuid}/history")
async def employment_history(employee_id: uuid.UUID, membership=Depends(require_permission("employees.history.view")),
                             db: AsyncSession = Depends(get_db)):
    await scoped_employee(db, membership.organization_id, employee_id)
    return (await db.scalars(select(EmployeeEmploymentHistory).where(EmployeeEmploymentHistory.organization_id == membership.organization_id,
                                                                       EmployeeEmploymentHistory.employee_id == employee_id)
                             .order_by(EmployeeEmploymentHistory.effective_date.desc(), EmployeeEmploymentHistory.created_at.desc()))).all()


@router.post("/{employee_id:uuid}/history", status_code=201)
async def add_history(employee_id: uuid.UUID, payload: HistoryCreate,
                      membership=Depends(require_permission("employees.update")), user: User = Depends(current_user),
                      db: AsyncSession = Depends(get_db)):
    await scoped_employee(db, membership.organization_id, employee_id)
    item = EmployeeEmploymentHistory(organization_id=membership.organization_id, employee_id=employee_id,
                                     changed_by=user.id, **payload.model_dump())
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return item


@router.get("/custom-fields")
async def list_custom_fields(membership=Depends(require_permission("employees.view")), db: AsyncSession = Depends(get_db)):
    return (await db.scalars(select(EmployeeCustomField).where(EmployeeCustomField.organization_id == membership.organization_id,
                                                                EmployeeCustomField.is_active.is_(True)).order_by(EmployeeCustomField.label))).all()


@router.post("/custom-fields", status_code=201)
async def create_custom_field(payload: CustomFieldCreate,
                              membership=Depends(require_permission("employees.update")), db: AsyncSession = Depends(get_db)):
    item = EmployeeCustomField(organization_id=membership.organization_id, **payload.model_dump())
    db.add(item)
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        problem(409, "custom_field_exists", "Custom field key already exists")
    await db.refresh(item)
    return item


def storage_path(storage_key: str) -> Path:
    from app.core.config import settings
    root = Path(settings.employee_storage_path).resolve()
    target = (root / storage_key).resolve()
    if root not in target.parents:
        problem(404, "document_not_found", "Document not found")
    return target


@router.get("/{employee_id:uuid}/documents")
async def list_documents(employee_id: uuid.UUID, membership=Depends(require_permission("employees.documents.view")),
                         db: AsyncSession = Depends(get_db)):
    await scoped_employee(db, membership.organization_id, employee_id)
    return (await db.scalars(select(EmployeeDocument).where(EmployeeDocument.organization_id == membership.organization_id,
                                                              EmployeeDocument.employee_id == employee_id)
                             .order_by(EmployeeDocument.created_at.desc()))).all()


@router.post("/{employee_id:uuid}/documents", status_code=201)
async def upload_document(employee_id: uuid.UUID, category: str = Query(min_length=2, max_length=80),
                          expires_on: date | None = None, notes: str | None = Query(default=None, max_length=1000),
                          upload: UploadFile = File(...), membership=Depends(require_permission("employees.documents.upload")),
                          user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    await scoped_employee(db, membership.organization_id, employee_id)
    filename = Path(upload.filename or "document").name
    suffix = Path(filename).suffix.lower()
    if suffix not in ALLOWED_DOCUMENTS:
        problem(415, "unsupported_document", "Only PDF, PNG, and JPEG documents are accepted")
    data = await upload.read(MAX_DOCUMENT_BYTES + 1)
    if not data or len(data) > MAX_DOCUMENT_BYTES:
        problem(413, "document_too_large", "Document must be between 1 byte and 10 MB")
    signatures = {".pdf": data.startswith(b"%PDF-"), ".png": data.startswith(b"\x89PNG\r\n\x1a\n"),
                  ".jpg": data.startswith(b"\xff\xd8\xff"), ".jpeg": data.startswith(b"\xff\xd8\xff")}
    if not signatures[suffix]: problem(415, "invalid_document_content", "File contents do not match the declared type")
    mime_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    key = f"{membership.organization_id}/{employee_id}/{uuid.uuid4().hex}{suffix}"
    target = storage_path(key)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)
    item = EmployeeDocument(organization_id=membership.organization_id, employee_id=employee_id, category=category.strip(),
                            original_filename=filename[:255], storage_key=key, mime_type=mime_type,
                            size_bytes=len(data), expires_on=expires_on, notes=notes, uploaded_by=user.id)
    db.add(item)
    await db.flush()
    await write_audit(db, membership.organization_id, user, "employee.document.uploaded", "employee_document", item.id)
    try:
        await db.commit()
    except Exception:
        await db.rollback()
        target.unlink(missing_ok=True)
        raise
    await db.refresh(item)
    return item


@router.get("/{employee_id:uuid}/documents/{document_id:uuid}")
async def download_document(employee_id: uuid.UUID, document_id: uuid.UUID,
                            membership=Depends(require_permission("employees.documents.view")), db: AsyncSession = Depends(get_db)):
    item = await db.scalar(select(EmployeeDocument).where(EmployeeDocument.id == document_id,
                                                           EmployeeDocument.employee_id == employee_id,
                                                           EmployeeDocument.organization_id == membership.organization_id))
    if not item: problem(404, "document_not_found", "Document not found")
    target = storage_path(item.storage_key)
    if not target.is_file(): problem(404, "document_not_found", "Document file is unavailable")
    return FileResponse(target, media_type=item.mime_type, filename=item.original_filename,
                        headers={"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"})


@router.delete("/{employee_id:uuid}/documents/{document_id:uuid}", status_code=204)
async def delete_document(employee_id: uuid.UUID, document_id: uuid.UUID,
                          membership=Depends(require_permission("employees.documents.delete")), user: User = Depends(current_user),
                          db: AsyncSession = Depends(get_db)):
    item = await db.scalar(select(EmployeeDocument).where(EmployeeDocument.id == document_id,
                                                           EmployeeDocument.employee_id == employee_id,
                                                           EmployeeDocument.organization_id == membership.organization_id))
    if not item: problem(404, "document_not_found", "Document not found")
    target = storage_path(item.storage_key)
    await write_audit(db, membership.organization_id, user, "employee.document.deleted", "employee_document", item.id)
    await db.delete(item)
    await db.commit()
    target.unlink(missing_ok=True)


async def read_import_rows(upload: UploadFile) -> tuple[str, list[dict]]:
    filename = Path(upload.filename or "employees.csv").name
    raw = await upload.read(MAX_IMPORT_BYTES + 1)
    if len(raw) > MAX_IMPORT_BYTES: problem(413, "import_too_large", "Import file must not exceed 5 MB")
    suffix = Path(filename).suffix.lower()
    if suffix == ".csv":
        text = raw.decode("utf-8-sig")
        rows = list(csv.DictReader(io.StringIO(text)))
    elif suffix == ".xlsx":
        try:
            from openpyxl import load_workbook
        except ImportError:
            problem(503, "xlsx_unavailable", "XLSX import dependency is not installed")
        workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
        sheet = workbook.active
        if sheet.max_row > 5001 or sheet.max_column > 50:
            workbook.close()
            problem(422, "invalid_import_rows", "XLSX must contain at most 5,000 data rows and 50 columns")
        values = list(sheet.iter_rows(values_only=True))
        headers = [str(value).strip() if value is not None else "" for value in values[0]] if values else []
        rows = [dict(zip(headers, [str(value).strip() if value is not None else "" for value in row]))
                for row in values[1:] if any(value is not None for value in row)]
        workbook.close()
    else:
        problem(415, "unsupported_import", "Upload a CSV or XLSX file")
    if not rows or len(rows) > 5000: problem(422, "invalid_import_rows", "Import must contain between 1 and 5,000 data rows")
    return filename, rows


@router.get("/import-template")
async def import_template(membership=Depends(require_permission("employees.import"))):
    output = io.StringIO(newline="")
    csv.writer(output).writerow(["employee_number", "first_name", "last_name", "joining_date", "employment_type",
                                 "employment_status", "personal_email", "phone_number"])
    return StreamingResponse(iter(["\ufeff" + output.getvalue()]), media_type="text/csv; charset=utf-8",
                             headers={"Content-Disposition": "attachment; filename=employee-import-template.csv"})


@router.post("/import/preview", status_code=201)
async def preview_import(upload: UploadFile = File(...), membership=Depends(require_permission("employees.import")),
                         user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    filename, rows = await read_import_rows(upload)
    existing = set((await db.scalars(select(Employee.employee_number).where(Employee.organization_id == membership.organization_id))).all())
    existing_numbers = {value.upper() for value in existing}
    branch_rows = (await db.scalars(select(Branch).where(Branch.organization_id == membership.organization_id))).all()
    department_rows = (await db.scalars(select(Department).where(Department.organization_id == membership.organization_id))).all()
    designation_rows = (await db.scalars(select(Designation).where(Designation.organization_id == membership.organization_id))).all()
    seen = set()
    results = []
    required_columns = {"first_name", "last_name", "joining_date"}
    for index, row in enumerate(rows, start=2):
        values = {str(k).strip().lower(): (str(v).strip() if v is not None else "") for k, v in row.items() if k}
        errors = []
        missing_columns = required_columns - set(values)
        if missing_columns: errors.extend(f"Missing column: {column}" for column in sorted(missing_columns))
        if not values.get("first_name"): errors.append("First name is required")
        if not values.get("last_name"): errors.append("Last name is required")
        email = values.get("personal_email", "")
        if email:
            from email_validator import EmailNotValidError, validate_email
            try:
                values["personal_email"] = validate_email(email, check_deliverability=False).normalized
            except EmailNotValidError:
                errors.append("Personal email is invalid")
        employment_type = values.get("employment_type", "full_time")
        if employment_type not in {"full_time", "part_time", "contract", "intern", "temporary"}:
            errors.append("Employment type is invalid")
        employment_status = values.get("employment_status", "active")
        if employment_status not in {"active", "on_leave", "probation", "terminated"}:
            errors.append("Employment status is invalid")
        try:
            if date.fromisoformat(values.get("joining_date", "")) > date.today(): errors.append("Joining date cannot be in the future")
        except ValueError: errors.append("Joining date must use YYYY-MM-DD")
        number = values.get("employee_number", "").upper()
        if number and (number in existing_numbers or number in seen): errors.append("Employee number already exists or is duplicated")
        if number: seen.add(number)
        values["employee_number"] = number
        for source_keys, rows, code_key, label in (("branch_id branch_code", branch_rows, "code", "Branch"),
                                                     ("department_id department_code", department_rows, "code", "Department"),
                                                     ("designation_id designation_code", designation_rows, "code", "Designation")):
            field_id, field_code = source_keys.split()
            supplied = values.get(field_id) or values.get(field_code)
            if supplied:
                match = None
                for record in rows:
                    if str(record.id).lower() == supplied.lower() or str(getattr(record, code_key)).lower() == supplied.lower() or str(getattr(record, "name", getattr(record, "title", ""))).lower() == supplied.lower():
                        match = record
                        break
                if not match:
                    errors.append(f"{label} does not belong to this organization")
                else:
                    values[field_id] = str(match.id)
            values.pop(field_code, None)
        results.append({"row": index, "values": values, "errors": errors})
    item = EmployeeImportJob(organization_id=membership.organization_id, created_by=user.id, original_filename=filename,
                             status="ready" if not any(r["errors"] for r in results) else "has_errors",
                             total_rows=len(rows), failed_rows=sum(bool(r["errors"]) for r in results), row_results=results)
    db.add(item)
    await db.commit()
    await db.refresh(item)
    return item


@router.post("/import/{job_id}/confirm")
async def confirm_import(job_id: uuid.UUID, membership=Depends(require_permission("employees.import")),
                         user: User = Depends(current_user), db: AsyncSession = Depends(get_db)):
    job = await db.scalar(select(EmployeeImportJob).where(EmployeeImportJob.id == job_id,
                                                           EmployeeImportJob.organization_id == membership.organization_id).with_for_update())
    if not job: problem(404, "import_job_not_found", "Import job not found")
    if job.status != "ready" or job.failed_rows:
        problem(409, "import_not_ready", "Correct all validation errors before confirming this import")
    if job.imported_rows: problem(409, "import_already_completed", "This import job has already been applied")
    items = []
    for result in job.row_results:
        values = result["values"]
        try:
            joining = date.fromisoformat(values["joining_date"])
            employee_number = values.get("employee_number") or await next_employee_number(db, membership.organization_id)
            item = Employee(organization_id=membership.organization_id,
                            employee_number=employee_number,
                            first_name=values["first_name"], last_name=values["last_name"], joining_date=joining,
                            employment_type=values.get("employment_type") or "full_time",
                            employment_status=values.get("employment_status") or "active",
                            personal_email=values.get("personal_email") or None, phone_number=values.get("phone_number") or None,
                            branch_id=uuid.UUID(values["branch_id"]) if values.get("branch_id") else None,
                            department_id=uuid.UUID(values["department_id"]) if values.get("department_id") else None,
                            designation_id=uuid.UUID(values["designation_id"]) if values.get("designation_id") else None)
            items.append(item)
        except (ValueError, KeyError):
            problem(422, "invalid_import_row", "Import data changed or is invalid")
    db.add_all(items)
    job.status = "completed"
    job.imported_rows = len(items)
    await write_audit(db, membership.organization_id, user, "employee.import.completed", "employee_import_job", job.id,
                      {"imported_rows": len(items)})
    try:
        await db.commit()
    except IntegrityError:
        await db.rollback()
        problem(409, "import_conflict", "Import was rolled back because employee numbers conflict with current data")
    return job


@router.get("/import/{job_id}")
async def get_import_job(job_id: uuid.UUID, membership=Depends(require_permission("employees.import")),
                         db: AsyncSession = Depends(get_db)):
    job = await db.scalar(select(EmployeeImportJob).where(EmployeeImportJob.id == job_id,
                                                           EmployeeImportJob.organization_id == membership.organization_id))
    if not job: problem(404, "import_job_not_found", "Import job not found")
    return job


@router.get("/import/{job_id}/errors")
async def import_error_report(job_id: uuid.UUID, membership=Depends(require_permission("employees.import")),
                              db: AsyncSession = Depends(get_db)):
    job = await db.scalar(select(EmployeeImportJob).where(EmployeeImportJob.id == job_id,
                                                           EmployeeImportJob.organization_id == membership.organization_id))
    if not job: problem(404, "import_job_not_found", "Import job not found")
    output = io.StringIO(newline="")
    writer = csv.writer(output)
    writer.writerow(["row", "errors"])
    for result in job.row_results:
        if result["errors"]: writer.writerow([result["row"], "; ".join(result["errors"])])
    return StreamingResponse(iter([output.getvalue()]), media_type="text/csv",
                             headers={"Content-Disposition": "attachment; filename=employee-import-errors.csv"})
