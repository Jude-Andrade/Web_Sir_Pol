from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    APP_NAME: str = "EVSU Classroom Scheduling & Reservation System"
    SECRET_KEY: str = "super-secret-jwt-key-change-in-prod"
    PASSWORD_SALT: str = "judelang"
    DATABASE_URL: str = "sqlite:///./evsu_classroom.db"
    ALGORITHM: str = "HS256"
    ACCESS_TOKEN_EXPIRE_MINUTES: int = 120

    # Anti-DoS & Bot Protection thresholds
    RATE_LIMIT_MAX_REQUESTS: int = 60
    RATE_LIMIT_WINDOW_SECONDS: int = 60
    AUTH_RATE_LIMIT_MAX: int = 5
    MAX_REQUEST_BODY_BYTES: int = 1_048_576  # 1 MB limit

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


settings = Settings()