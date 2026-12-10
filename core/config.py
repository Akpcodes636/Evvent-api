from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    DATABASE_URL: str
    RESET_TOKEN_EXPIRES_MINUTES: int = 1440 
    JWT_SECRET: str = "change-this-development-secret-before-production"
    ACCESS_TOKEN_EXPIRES_MINUTES: int = 60
    REFRESH_TOKEN_EXPIRES_DAYS: int = 30
    SMTP_HOST: str = "smtp.gmail.com"
    SMTP_PORT: int = 587
    SMTP_USERNAME: str = ""
    SMTP_PASSWORD: str = ""
    SMTP_FROM_EMAIL: str = ""
    SMTP_FROM_NAME: str = "Evvent"

    # Emails go through Brevo when its API key is set, otherwise through SMTP.
    # The sender must be verified in Brevo.
    BREVO_API_KEY: str | None = None
    BREVO_SENDER_EMAIL: str | None = None
    BREVO_SENDER_NAME: str = "Evvent"

    # Public address of this API, used for the QR code image in Brevo emails,
    # e.g. https://evvent-api.onrender.com
    API_PUBLIC_URL: str | None = None

    PAYSTACK_SECRET_KEY: str | None = None
    PAYSTACK_BASE_URL: str = "https://myevvnt.netlify.app/payments"
    FRONTEND_BASE_URL: str = "https://myevvnt.netlify.app"

    # Inbox that receives "Send us a message" contact form submissions.
    # Falls back to the Brevo/SMTP sender address when unset.
    CONTACT_INBOX_EMAIL: str | None = None

    # Page where users choose a new password. "?token=..." is added to it.
    PASSWORD_RESET_URL: str = "https://myevvnt-ng.netlify.app/auth/reset-password"

    # Page where invited check-in staff accept an invite. "?token=..." is added
    # to it. Defaults to FRONTEND_BASE_URL + "/staff-invite" when unset.
    STAFF_INVITE_URL: str | None = None
    STAFF_INVITE_EXPIRES_DAYS: int = 7

    # Only used by the Celery job that completes past events, not for emails.
    REDIS_URL: str = "redis://localhost:6379/0"

    # How often the API checks recent pending orders against Paystack (0 = off),
    # and how recently an order's payment must have been started to be checked.
    PAYSTACK_RECONCILE_INTERVAL_SECONDS: int = 300
    PAYSTACK_RECONCILE_LOOKBACK_HOURS: int = 24

    # Fee (in kobo) charged to an organizer to feature their event.
    # Default: ₦5,000 = 500,000 kobo
    FEATURE_FEE: int = 500000

    # Admin commission rate on every paid ticket sale (0.05 = 5%)
    ADMIN_COMMISSION_RATE: float = 0.05

    model_config = SettingsConfigDict(
    env_file=Path(__file__).resolve().parent.parent / ".env",
    env_file_encoding="utf-8",
    extra="ignore",
)

settings = Settings()

