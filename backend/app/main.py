from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from app.api.routes import router
from app.api.employees import router as employee_router
from app.api.workforce import router as workforce_router
from app.api.payroll import router as payroll_router
from app.core.config import settings

app = FastAPI(title=settings.app_name, version="0.1.0", openapi_url="/api/v1/openapi.json")
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_credentials=True, allow_methods=["*"], allow_headers=["*"])
app.include_router(router, prefix="/api/v1")
app.include_router(employee_router, prefix="/api/v1")
app.include_router(workforce_router, prefix="/api/v1")
app.include_router(payroll_router, prefix="/api/v1")

@app.exception_handler(Exception)
async def internal_error(request: Request, exc: Exception):
    return JSONResponse(status_code=500, content={"error": {"code": "internal_error", "message": "An unexpected error occurred"}})
