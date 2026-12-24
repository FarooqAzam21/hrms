from pydantic import field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    app_name: str = "PeopleOps HRMS"
    environment: str = "development"
    database_url: str = "postgresql+asyncpg://hrms:hrms@localhost:5432/hrms"
    redis_url: str = "redis://localhost:6379/0"
    jwt_secret_key: str
    jwt_access_minutes: int = 20
    jwt_refresh_days: int = 14
    frontend_origins: str = "http://localhost:5173"
    auth_cookie_secure: bool = False
    auth_cookie_samesite: str = "lax"
    csrf_secret_key: str | None = None
    employee_storage_path: str = "./private_employee_documents"

    @field_validator("jwt_secret_key")
    @classmethod
    def validate_secret(cls, value: str) -> str:
        if len(value) < 32 or value.lower().startswith("replace-"):
            raise ValueError("JWT_SECRET_KEY must be a unique secret with at least 32 characters")
        return value

    @field_validator("csrf_secret_key")
    @classmethod
    def validate_csrf_secret(cls, value: str | None) -> str | None:
        if value is not None and (len(value) < 32 or value.lower().startswith("use-a-different")):
            raise ValueError("CSRF_SECRET_KEY must be a unique secret with at least 32 characters")
        return value

    @property
    def cors_origins(self) -> list[str]:
        return [v.strip() for v in self.frontend_origins.split(",") if v.strip()]

    @property
    def effective_csrf_secret(self) -> str:
        return self.csrf_secret_key or self.jwt_secret_key

    @model_validator(mode="after")
    def validate_cookie_settings(self):
        same_site = self.auth_cookie_samesite.lower()
        if same_site not in {"lax", "strict", "none"}:
            raise ValueError("AUTH_COOKIE_SAMESITE must be lax, strict, or none")
        if same_site == "none" and not self.auth_cookie_secure:
            raise ValueError("AUTH_COOKIE_SECURE must be true when AUTH_COOKIE_SAMESITE=none")
        if self.environment.lower() == "production" and not self.auth_cookie_secure:
            raise ValueError("AUTH_COOKIE_SECURE must be true in production")
        if self.environment.lower() == "production" and not self.csrf_secret_key:
            raise ValueError("CSRF_SECRET_KEY must be configured separately in production")
        if self.csrf_secret_key and self.csrf_secret_key == self.jwt_secret_key:
            raise ValueError("CSRF_SECRET_KEY must differ from JWT_SECRET_KEY")
        return self

settings = Settings()
