from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    # Application
    APP_NAME: str = "TutorSlot"
    API_V1_PREFIX: str = "/api/v1"
    # Database connections
    DATABASE_URL: str = (
        "postgresql+asyncpg://tutorslot:tutorslot@localhost:5432/tutorslot"
    )
    MONGO_URL: str = "mongodb://localhost:27017"
    MONGO_DB: str = "tutorslot"
    REDIS_URL: str = "redis://localhost:6379/0"
    # Authentication
    JWT_SECRET: str = "change-me-in-development"
    JWT_ALGORITHM: str = "HS256"
    ACCESS_TOKEN_MINUTES: int = 15
    REFRESH_TOKEN_DAYS: int = 7
    # Frontend
    CORS_ORIGINS: str = "http://localhost:5173"
    # Monitoring
    SENTRY_DSN: str = ""
    # Owner account
    OWNER_EMAIL: str = "owner@example.com"
    OWNER_PASSWORD: str = "change-me-now"
    OWNER_NAME: str = "Owner"
    ORG_NAME: str = "TutorSlot"
    # Booking business rules
    HOLD_MINUTES: int = 10
    MIN_NOTICE_HOURS: int = 2
    BOOKING_HORIZON_DAYS: int = 30
    BUFFER_MIN: int = 10
    BUFFER_APPLIES_ABOVE_MIN: int = 60
    # Commission and credits
    COMMISSION_BPS: int = 1000
    CHOICE_WINDOW_DAYS: int = 7
    CREDIT_VALID_DAYS: int = 60
    AUTO_COMPLETE_HOURS: int = 48
    # Tutor application rules
    MAX_REJECTIONS: int = 3
    REJECTION_LOCK_DAYS: int = 30
    # File storage
    S3_ENDPOINT_URL: str = "http://localhost:9000"
    S3_ACCESS_KEY: str = "minio"
    S3_SECRET_KEY: str = "minio12345"
    S3_BUCKET: str = "tutorslot-private"
    S3_REGION: str = "us-east-1"
    SIGNED_URL_SECONDS: int = 300
    MAX_UPLOAD_MB: int = 5
    # Email
    SMTP_HOST: str = "localhost"
    SMTP_PORT: int = 1025
    SMTP_FROM: str = "no-reply@tutorslot.local"
    SMTP_USERNAME: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_STARTTLS: bool = False
    SMTP_USE_SSL: bool = False
    SMTP_TIMEOUT_SECONDS: int = 10
    # Payments
    RAZORPAY_KEY_ID: str = ""
    RAZORPAY_KEY_SECRET: str = ""
    RAZORPAY_WEBHOOK_SECRET: str = ""
    model_config = SettingsConfigDict(
        env_file=Path(__file__).resolve().parents[3] / ".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    @property
    def cors_origin_list(self) -> list[str]:
        return [
            origin.strip()
            for origin in self.CORS_ORIGINS.split(",")
            if origin.strip()
        ]

settings = Settings()
