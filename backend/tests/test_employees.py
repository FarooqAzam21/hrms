import uuid
from io import BytesIO

from openpyxl import Workbook


def register(client, email="employee-owner@example.com", organization="Employee Org"):
    response = client.post("/api/v1/auth/register", json={
        "email": email,
        "full_name": "Employee Owner",
        "password": "employee-owner-password-123",
        "organization_name": organization,
    })
    assert response.status_code == 201
    return response.json()


def headers_for(client, session):
    organizations = client.get("/api/v1/organizations", headers={
        "Authorization": f"Bearer {session['access_token']}"
    }).json()
    return {"Authorization": f"Bearer {session['access_token']}",
            "X-Organization-ID": organizations[0]["id"]}, organizations[0]["id"]


def employee_payload(**changes):
    return {"first_name": "Sam", "last_name": "Rivera", "joining_date": "2024-04-01", **changes}


def test_employee_directory_crud_archive_and_history(client):
    session = register(client)
    headers, organization_id = headers_for(client, session)
    assert client.get("/api/v1/employees", headers=headers).status_code == 200
    created = client.post("/api/v1/employees", json=employee_payload(), headers=headers)
    assert created.status_code == 201, created.text
    employee = created.json()
    assert employee["employee_number"].startswith("EMP-")
    assert employee["organization_id"] == organization_id

    searched = client.get("/api/v1/employees?q=Rivera&page=1&page_size=1", headers=headers).json()
    assert searched["total"] == 1
    assert searched["items"][0]["id"] == employee["id"]
    changed = client.patch(f"/api/v1/employees/{employee['id']}", json={
        "employment_status": "on_leave", "change_reason": "Approved leave", "effective_date": "2025-01-02"
    }, headers=headers)
    assert changed.status_code == 200
    history = client.get(f"/api/v1/employees/{employee['id']}/history", headers=headers)
    assert history.status_code == 200
    assert any(row["change_type"] == "employee.updated" for row in history.json())

    archived = client.post(f"/api/v1/employees/{employee['id']}/archive", headers=headers)
    assert archived.status_code == 200 and archived.json()["archived_at"]
    assert client.get("/api/v1/employees", headers=headers).json()["total"] == 0
    restored = client.post(f"/api/v1/employees/{employee['id']}/reactivate", headers=headers)
    assert restored.status_code == 200 and restored.json()["archived_at"] is None
    exported = client.get("/api/v1/employees/export", headers=headers)
    assert exported.status_code == 200 and "Sam" in exported.text


def test_employee_tenant_assignments_manager_cycles_and_authorization(client):
    first = register(client)
    first_headers, _ = headers_for(client, first)
    second = register(client, "other-employee-owner@example.com", "Other Employee Org")
    second_headers, _ = headers_for(client, second)
    branch = client.post("/api/v1/branches", json={"name": "Other HQ", "code": "OTHER"}, headers=second_headers)
    assert branch.status_code == 201

    rejected = client.post("/api/v1/employees", json=employee_payload(branch_id=branch.json()["id"]), headers=first_headers)
    assert rejected.status_code == 422
    outsider_employee = client.post("/api/v1/employees", json=employee_payload(), headers=second_headers).json()
    denied = client.get(f"/api/v1/employees/{outsider_employee['id']}", headers=first_headers)
    assert denied.status_code == 404
    assert client.get(f"/api/v1/employees/{uuid.uuid4()}").status_code == 401

    manager = client.post("/api/v1/employees", json=employee_payload(employee_number="MGR-1"), headers=first_headers).json()
    report = client.post("/api/v1/employees", json=employee_payload(
        employee_number="REP-1", first_name="Taylor", reporting_manager_id=manager["id"]), headers=first_headers)
    assert report.status_code == 201
    self_manager = client.patch(f"/api/v1/employees/{manager['id']}", json={
        "reporting_manager_id": manager["id"]
    }, headers=first_headers)
    assert self_manager.status_code == 422
    cycle = client.patch(f"/api/v1/employees/{manager['id']}", json={
        "reporting_manager_id": report.json()["id"]
    }, headers=first_headers)
    assert cycle.status_code == 422

    forbidden = client.post("/api/v1/employees", json=employee_payload(), headers={
        "Authorization": f"Bearer {second['access_token']}",
        "X-Organization-ID": first_headers["X-Organization-ID"],
    })
    assert forbidden.status_code == 404


def test_employee_import_is_previewed_and_all_or_nothing(client):
    session = register(client)
    headers, _ = headers_for(client, session)
    invalid = client.post("/api/v1/employees/import/preview", headers=headers,
                          files={"upload": ("employees.csv", b"first_name,last_name,joining_date\nAlex,Kim,not-a-date\n", "text/csv")})
    assert invalid.status_code == 201
    assert invalid.json()["status"] == "has_errors"
    assert client.post(f"/api/v1/employees/import/{invalid.json()['id']}/confirm", headers=headers).status_code == 409
    assert client.get("/api/v1/employees", headers=headers).json()["total"] == 0

    preview = client.post("/api/v1/employees/import/preview", headers=headers,
                          files={"upload": ("employees.csv", b"employee_number,first_name,last_name,joining_date\nIMP-1,Alex,Kim,2023-06-01\n", "text/csv")})
    assert preview.status_code == 201 and preview.json()["status"] == "ready"
    confirmed = client.post(f"/api/v1/employees/import/{preview.json()['id']}/confirm", headers=headers)
    assert confirmed.status_code == 200 and confirmed.json()["imported_rows"] == 1
    assert client.get("/api/v1/employees", headers=headers).json()["total"] == 1


def test_xlsx_import_preview(client):
    session = register(client)
    headers, _ = headers_for(client, session)
    workbook = Workbook()
    sheet = workbook.active
    sheet.append(["employee_number", "first_name", "last_name", "joining_date"])
    sheet.append(["XLS-1", "Morgan", "Lee", "2023-09-12"])
    content = BytesIO()
    workbook.save(content)
    preview = client.post("/api/v1/employees/import/preview", headers=headers,
                          files={"upload": ("employees.xlsx", content.getvalue(),
                                             "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")})
    assert preview.status_code == 201
    assert preview.json()["status"] == "ready"
    assert preview.json()["row_results"][0]["values"]["first_name"] == "Morgan"


def test_employee_document_upload_validation_and_tenant_scope(client, tmp_path, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "employee_storage_path", str(tmp_path / "private"))
    session = register(client)
    headers, _ = headers_for(client, session)
    employee = client.post("/api/v1/employees", json=employee_payload(), headers=headers).json()
    invalid = client.post(f"/api/v1/employees/{employee['id']}/documents?category=contract", headers=headers,
                          files={"upload": ("bad.pdf", b"not a pdf", "application/pdf")})
    assert invalid.status_code == 415
    uploaded = client.post(f"/api/v1/employees/{employee['id']}/documents?category=contract", headers=headers,
                           files={"upload": ("contract.pdf", b"%PDF-1.7 test", "application/pdf")})
    assert uploaded.status_code == 201
    document_id = uploaded.json()["id"]
    downloaded = client.get(f"/api/v1/employees/{employee['id']}/documents/{document_id}", headers=headers)
    assert downloaded.status_code == 200 and downloaded.content.startswith(b"%PDF-")
    assert client.get(f"/api/v1/employees/{uuid.uuid4()}/documents/{document_id}", headers=headers).status_code == 404
    other = register(client, "document-outsider@example.com", "Other Document Org")
    other_headers, _ = headers_for(client, other)
    assert client.get(f"/api/v1/employees/{employee['id']}/documents/{document_id}", headers=other_headers).status_code == 404
    assert client.delete(f"/api/v1/employees/{employee['id']}/documents/{document_id}", headers=other_headers).status_code == 404
    deleted = client.delete(f"/api/v1/employees/{employee['id']}/documents/{document_id}", headers=headers)
    assert deleted.status_code == 204


def test_custom_field_requirements_and_employee_assignment_options(client):
    session = register(client)
    headers, _ = headers_for(client, session)
    created_field = client.post("/api/v1/employees/custom-fields", headers=headers, json={
        "key": "shirt_size", "label": "Shirt size", "data_type": "select", "required": True,
        "options": ["S", "M", "L"],
    })
    assert created_field.status_code == 201
    missing = client.post("/api/v1/employees", headers=headers, json=employee_payload())
    assert missing.status_code == 422
    created = client.post("/api/v1/employees", headers=headers, json=employee_payload(
        custom_values={"shirt_size": "M"}))
    assert created.status_code == 201
    options = client.get("/api/v1/employees/options", headers=headers)
    assert options.status_code == 200
    assert options.json()["custom_fields"][0]["key"] == "shirt_size"


def test_member_without_employee_permissions_cannot_read_or_create(client):
    session = register(client)
    owner_headers, organization_id = headers_for(client, session)
    organization = client.get("/api/v1/organizations", headers=owner_headers).json()[0]
    unassigned = client.put(f"/api/v1/memberships/{organization['membership_id']}/roles", headers=owner_headers,
                            json={"role_ids": []})
    assert unassigned.status_code == 200
    denied_read = client.get("/api/v1/employees", headers=owner_headers)
    assert denied_read.status_code == 403
    denied = client.post("/api/v1/employees", headers=owner_headers, json=employee_payload())
    assert denied.status_code == 403
    denied_options = client.get("/api/v1/employees/options", headers=owner_headers)
    assert denied_options.status_code == 403
    other = register(client, "employee-viewer@example.com", "Viewer Org")
    denied_cross_tenant = client.get("/api/v1/employees/options", headers={
        "Authorization": f"Bearer {other['access_token']}", "X-Organization-ID": organization_id,
    })
    assert denied_cross_tenant.status_code == 404
