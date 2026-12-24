# PeopleOps HRMS — Phase 2 Workforce Management

FastAPI, SQLAlchemy, Alembic, and React/Vite modular monolith. Phase 0 authentication, organization switching, RBAC, and tenant membership remain the foundation. Phase 1 adds Employee Management; Phase 2 adds attendance, shifts, leave, and overtime. Payroll is not included.

## Requirements

- Python 3.11+
- Node.js 18+
- PostgreSQL 16+ for normal development and production
- Redis 7 remains available for future queued work; employee imports are currently bounded synchronous jobs

## Local setup

Configure `backend/.env` with a PostgreSQL `DATABASE_URL`, unique random `JWT_SECRET_KEY` and `CSRF_SECRET_KEY` values of at least 32 characters, and frontend origin `http://localhost:5173`. Keep the secret values private and distinct. Set `AUTH_COOKIE_SECURE=true` behind HTTPS in production.

Alembic loads only `DATABASE_URL` from `backend/.env` or the process environment; migration commands do not require JWT or CSRF secrets. If no database URL is configured, Alembic stops instead of falling back to a database URL from `alembic.ini`.

```powershell
docker compose up -d
cd backend
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e ".[dev]"
alembic upgrade head
uvicorn app.main:app --reload
```

In another terminal:

```powershell
cd frontend
npm ci
npm run dev
```

Open `http://localhost:5173`. OpenAPI is at `http://localhost:8000/docs`; health is `GET /api/v1/health`.

## Employee features

- Tenant-scoped employee directory with search, department/designation/branch/status/type filters, sorting, pagination, and CSV export.
- Profile create, edit, archive, and reactivate workflows. Employee numbers are unique within each organization and generated under an organization row lock with a database uniqueness constraint.
- Organization-scoped branch, department, designation, manager, and optional active member account assignment. The API rejects cross-organization assignments, manager self-reference, and cycles.
- Personal/employment fields, skills, certifications, organization-defined custom fields, addresses, emergency contacts, and notes.
- Private PDF/PNG/JPEG upload, tenant checked download/preview and delete. Files use generated storage keys under `EMPLOYEE_STORAGE_PATH` (default `./private_employee_documents`); this directory must be backed up and excluded from public static hosting.
- Employment change history and audit events for employee profile changes and archive/reactivation.
- CSV/XLSX preview and row validation, downloadable CSV error report, and all-or-nothing import confirmation. Inputs are capped at 5 MB and 5,000 rows. XLSX support uses `openpyxl`.

## Phase 2 workforce features

- Organization-scoped effective-dated attendance policies with IANA timezones, shift assignments and schedules, weekly-off policies, holiday calendars, immutable attendance events, derived daily records, correction requests, and audit history.
- Employee attendance check-in, break, and check-out endpoints; daily summaries, date-range summaries and CSV export.
- Leave types and effective-dated policies, policy assignments, employee balances, idempotent accrual and carry-forward ledger entries, leave requests, approval decisions, cancellation and balance restoration.
- Overtime policies, requests, duration calculation, and approval records.
- React attendance, leave request, shift setup, and overtime request pages. The API remains authoritative for tenant membership and permissions.

Periodic accrual, carry-forward, expiry, and missing-checkout reconciliation are explicit API operations; no Celery beat schedule is configured in this phase. Device ingestion, attachments on correction/leave requests, and browser-driven end-to-end verification are not included.

Employee and User are separate records. Employees do not need login accounts. Employee operations are protected by organization-specific permissions; the backend checks authorization and tenant ownership on every request. New organization owner roles receive employee permissions at registration; migration 0002 assigns them to existing system owner roles.

## API routes

- `GET /api/v1/employees` — filters, sort, pagination
- `GET /api/v1/employees/options` — tenant-owned assignment options
- `POST /api/v1/employees`, `GET /api/v1/employees/{id}`, `PATCH /api/v1/employees/{id}`
- `POST /api/v1/employees/{id}/archive`, `POST /api/v1/employees/{id}/reactivate`, `POST /api/v1/employees/bulk-archive`
- `GET /api/v1/employees/export`
- `PUT /api/v1/employees/{id}/addresses`, `POST /api/v1/employees/{id}/emergency-contacts`
- `GET/POST /api/v1/employees/{id}/history`
- `GET/POST /api/v1/employees/custom-fields`
- `GET/POST /api/v1/employees/{id}/documents`, `GET/DELETE /api/v1/employees/{id}/documents/{document_id}`
- `GET /api/v1/employees/import-template`, `POST /api/v1/employees/import/preview`, `POST /api/v1/employees/import/{job_id}/confirm`, `GET /api/v1/employees/import/{job_id}`, `GET /api/v1/employees/import/{job_id}/errors`

## Migrations

Alembic history is `0001_phase0` followed by `0002_employee` (head). The Phase 0 migration now names only Phase 0 tables so a later migration downgrade cannot accidentally remove employee tables. Migration 0002 creates employee tables and indexes while preserving Phase 0 tables and adds employee permissions. Downgrade 0002 removes employee tables and those permissions.

Migration 0003 adds tenant-scoped attendance, shifts, leave, and overtime tables and grants workforce permissions to existing system roles. It passed SQLite upgrade/current/downgrade-to-base/re-upgrade against a disposable file. PostgreSQL migration verification remains outstanding: PostgreSQL 18 was listening on local port 5433, but credentials for the existing `hrms` user failed authentication. No existing credentials or databases were modified, and Docker was unavailable. `migrations/env.py` also contained leading stray backticks that prevented Alembic from loading; those were removed. Do not run downgrade against a database with data to preserve.

When disposable PostgreSQL credentials are available, verify from `backend`:

```powershell
$env:DATABASE_URL = "postgresql+asyncpg://<USER>:<PASSWORD>@localhost:5433/<DISPOSABLE_DATABASE>"
alembic upgrade head
alembic current
alembic downgrade base
alembic upgrade head
alembic current
```

## Tests and checks

Backend tests use an isolated SQLite file per test, which is not a substitute for PostgreSQL migration verification:

```powershell
cd backend
$env:JWT_SECRET_KEY = "local-test-secret-at-least-32-characters"
python -m pytest tests -q
```

Frontend checks:

```powershell
cd frontend
npm ci
npm run lint
npm run build
```

Backend tests include employee workflows and Phase 2 attendance event transitions, correction audit events, shift conflicts and schedule overrides, holiday summaries, leave ledger idempotency and restoration, tenant validation, and overtime approval. Frontend lint and Vite production build pass. Browser-based interactive verification was unavailable in this environment.

## Phase 2.1 workforce automation

Celery Beat schedules organization-scoped leave accrual at 02:15 UTC, carry-forward/expiry at 02:30 UTC, and missing-checkout reconciliation every 15 minutes. Organization timezone settings are used for leave periods; attendance reconciliation uses each applicable policy and shift timezone. Tasks use per-organization execution records, idempotency keys, and retries.

Run Redis, then start the API and the worker processes from `backend` with the same `.env` and database configuration. On Windows, use Celery's solo worker pool:

```powershell
cd backend
celery -A app.celery_app:celery_app worker --pool=solo --loglevel=INFO
```

In a separate terminal:

```powershell
cd backend
celery -A app.celery_app:celery_app beat --loglevel=INFO
```

The scheduled tasks can be run repeatedly; completed organization periods are skipped and failed runs retain status and error details for inspection through `GET /api/v1/workforce/task-runs` by an authorized workforce administrator.

## Current limitations

- Employee imports are synchronous and bounded to 5,000 rows; there is no background worker workflow or arbitrary source-column mapping yet. Expected headers are described by the downloadable template.
- Employee avatar/profile photo upload, document replacement, and document verification UI are not included in this slice.
- Organization structure records are reused, but the existing foundation has create/list endpoints and no branch/department/designation editing UI in the employee module.
- PostgreSQL-specific migration verification still needs credentials for a disposable database.
- PostgreSQL migration verification still needs valid credentials for a disposable database. SQLite migration checks are not PostgreSQL verification.
- Browser verification is limited to the local synthetic account smoke checks; it is not a substitute for role-specific testing with production identity providers.
