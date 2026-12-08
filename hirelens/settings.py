"""
Django settings for HireLens AI.

Configured for Django 6.1+ with the official Django MongoDB Backend
and Render-compatible environment variables.
"""

import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_list(name: str, default: str = "") -> list[str]:
    raw = os.getenv(name, default)
    return [item.strip() for item in raw.split(",") if item.strip()]


DEBUG = _env_bool("DJANGO_DEBUG", default=True)

SECRET_KEY = os.getenv("DJANGO_SECRET_KEY", "").strip()
_INSECURE_KEY_PREFIXES = ("replace-with-", "dev-only-", "django-insecure-", "change-me", "<")
if not SECRET_KEY:
    if DEBUG:
        SECRET_KEY = "dev-only-insecure-secret-key-change-in-production"
    else:
        raise ImproperlyConfigured("DJANGO_SECRET_KEY environment variable must be set when DEBUG is False.")
elif not DEBUG and (
    len(SECRET_KEY) < 32
    or any(SECRET_KEY.lower().startswith(prefix) for prefix in _INSECURE_KEY_PREFIXES)
):
    raise ImproperlyConfigured(
        "DJANGO_SECRET_KEY must be a unique high-entropy key (>=32 chars) when DEBUG is False."
    )

ALLOWED_HOSTS = _env_list("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1")
RENDER_EXTERNAL_HOSTNAME = os.getenv("RENDER_EXTERNAL_HOSTNAME", "").strip()
if RENDER_EXTERNAL_HOSTNAME and RENDER_EXTERNAL_HOSTNAME not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append(RENDER_EXTERNAL_HOSTNAME)

if not DEBUG and ("*" in ALLOWED_HOSTS or not ALLOWED_HOSTS):
    raise ImproperlyConfigured(
        "DJANGO_ALLOWED_HOSTS must list explicit hostnames (wildcards '*' are forbidden when DEBUG is False)."
    )

CSRF_TRUSTED_ORIGINS = _env_list(
    "CSRF_TRUSTED_ORIGINS", "http://localhost:8000,http://127.0.0.1:8000"
)
if RENDER_EXTERNAL_HOSTNAME:
    render_origin = f"https://{RENDER_EXTERNAL_HOSTNAME}"
    if render_origin not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(render_origin)
if not DEBUG and (
    not CSRF_TRUSTED_ORIGINS
    or any("*" in origin for origin in CSRF_TRUSTED_ORIGINS)
):
    raise ImproperlyConfigured(
        "CSRF_TRUSTED_ORIGINS must define explicit HTTPS origins when DEBUG is False."
    )

SITE_URL = os.getenv("SITE_URL", "")
if not SITE_URL:
    SITE_URL = f"https://{RENDER_EXTERNAL_HOSTNAME}" if RENDER_EXTERNAL_HOSTNAME else "http://127.0.0.1:8000"

INSTALLED_APPS = [
    "hirelens.apps.MongoAdminConfig",
    "hirelens.apps.MongoAuthConfig",
    "hirelens.apps.MongoContentTypesConfig",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django_mongodb_backend",
    "core.apps.CoreConfig",
    "accounts.apps.AccountsConfig",
    "recruitment.apps.RecruitmentConfig",
    "github_analyzer.apps.GithubAnalyzerConfig",
    "interviews.apps.InterviewsConfig",
    "ai_assistant.apps.AiAssistantConfig",
    "onboarding.apps.OnboardingConfig",
]

AUTH_USER_MODEL = "accounts.User"
LOGIN_URL = "accounts:login"
LOGIN_REDIRECT_URL = "core:dashboard"
LOGOUT_REDIRECT_URL = "accounts:login"

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "core.middleware.ActiveOrganizationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "hirelens.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "core.context_processors.workspace_context",
                "core.context_processors.notifications_context",
            ],
        },
    },
]

WSGI_APPLICATION = "hirelens.wsgi.application"
ASGI_APPLICATION = "hirelens.asgi.application"

# Database: Official Django MongoDB Backend
_RAW_MONGODB_URI = os.getenv("MONGODB_URI", "").strip()
if not DEBUG:
    if not _RAW_MONGODB_URI or _RAW_MONGODB_URI.startswith("mongodb://<") or "<username>" in _RAW_MONGODB_URI:
        raise ImproperlyConfigured(
            "MONGODB_URI must be explicitly configured for production when DEBUG is False."
        )
    if "localhost" in _RAW_MONGODB_URI or "127.0.0.1" in _RAW_MONGODB_URI:
        raise ImproperlyConfigured(
            "Local development MongoDB fallback URI cannot be used when DEBUG is False."
        )
_MONGODB_URI = _RAW_MONGODB_URI or "mongodb://localhost:27017/"

DATABASES = {
    "default": {
        "ENGINE": "django_mongodb_backend",
        "HOST": _MONGODB_URI,
        "NAME": os.getenv("MONGODB_DB_NAME", "hirelens_ai"),
        "TEST": {
            "NAME": os.getenv("MONGODB_TEST_DB_NAME", "hirelens_ai_test"),
        },
    },
}

DATABASE_ROUTERS = ["django_mongodb_backend.routers.MongoRouter"]

DEFAULT_AUTO_FIELD = "django_mongodb_backend.fields.ObjectIdAutoField"

MIGRATION_MODULES = {
    "admin": "mongo_migrations.admin",
    "auth": "mongo_migrations.auth",
    "contenttypes": "mongo_migrations.contenttypes",
}

AUTH_PASSWORD_VALIDATORS = [
    {
        "NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.CommonPasswordValidator",
    },
    {
        "NAME": "django.contrib.auth.password_validation.NumericPasswordValidator",
    },
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = Path(os.getenv("STATIC_ROOT", str(BASE_DIR / "staticfiles")))

MEDIA_URL = "/media/"
_media_root = os.getenv("MEDIA_ROOT", "media")
MEDIA_ROOT = Path(_media_root) if Path(_media_root).is_absolute() else BASE_DIR / _media_root

# Protected storage outside MEDIA_ROOT/MEDIA_URL so private resumes are never publicly served
_protected_root = os.getenv("PROTECTED_UPLOADS_ROOT", "protected_uploads")
PROTECTED_UPLOADS_ROOT = (
    Path(_protected_root)
    if Path(_protected_root).is_absolute()
    else BASE_DIR / _protected_root
)

FILE_STORAGE_BACKEND = os.getenv("FILE_STORAGE_BACKEND", "auto").strip().lower()

STORAGES = {
    "default": {
        "BACKEND": "core.storage.HireLensMediaStorage",
    },
    "staticfiles": {
        "BACKEND": (
            "django.contrib.staticfiles.storage.StaticFilesStorage"
            if DEBUG
            else "whitenoise.storage.CompressedManifestStaticFilesStorage"
        ),
    },
}

# Email configuration
EMAIL_BACKEND = os.getenv(
    "EMAIL_BACKEND", "django.core.mail.backends.console.EmailBackend"
)
EMAIL_HOST = os.getenv("EMAIL_HOST", "")
EMAIL_PORT = int(os.getenv("EMAIL_PORT", "587"))
EMAIL_USE_TLS = _env_bool("EMAIL_USE_TLS", default=True)
EMAIL_HOST_USER = os.getenv("EMAIL_HOST_USER", "")
EMAIL_HOST_PASSWORD = os.getenv("EMAIL_HOST_PASSWORD", "")
DEFAULT_FROM_EMAIL = os.getenv("DEFAULT_FROM_EMAIL", "noreply@hirelens.local")

# External API keys (consumed by Phase 3+ service modules; never hardcoded)
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "")
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
AI_ENABLED = _env_bool("AI_ENABLED", default=True)
GEMINI_TIMEOUT_SECONDS = int(os.getenv("GEMINI_TIMEOUT_SECONDS", "25"))
GEMINI_MAX_RETRIES = int(os.getenv("GEMINI_MAX_RETRIES", "2"))
GEMINI_MAX_INPUT_CHARS = int(os.getenv("GEMINI_MAX_INPUT_CHARS", "12000"))
GEMINI_MAX_OUTPUT_TOKENS = int(os.getenv("GEMINI_MAX_OUTPUT_TOKENS", "2048"))
DAILY_API_KEY = os.getenv("DAILY_API_KEY", "")
DAILY_DOMAIN = os.getenv("DAILY_DOMAIN", "")
DAILY_API_BASE_URL = os.getenv("DAILY_API_BASE_URL", "https://api.daily.co/v1")
VIDEO_PROVIDER = os.getenv("VIDEO_PROVIDER", "daily")
DAILY_ROOM_EXPIRY_BUFFER_MINUTES = int(os.getenv("DAILY_ROOM_EXPIRY_BUFFER_MINUTES", "60"))
INTERVIEW_JOIN_WINDOW_BEFORE_MINUTES = int(
    os.getenv("INTERVIEW_JOIN_WINDOW_BEFORE_MINUTES", "15")
)
INTERVIEW_JOIN_WINDOW_AFTER_MINUTES = int(
    os.getenv("INTERVIEW_JOIN_WINDOW_AFTER_MINUTES", "30")
)
GITHUB_API_TOKEN = os.getenv("GITHUB_API_TOKEN", "")
GITHUB_API_BASE_URL = os.getenv("GITHUB_API_BASE_URL", "https://api.github.com")
GITHUB_REQUEST_TIMEOUT_SECONDS = int(os.getenv("GITHUB_REQUEST_TIMEOUT_SECONDS", "8"))
GITHUB_COMMIT_WINDOW_DAYS = int(os.getenv("GITHUB_COMMIT_WINDOW_DAYS", "90"))
GITHUB_REFRESH_COOLDOWN_SECONDS = int(os.getenv("GITHUB_REFRESH_COOLDOWN_SECONDS", "60"))

# Production HTTPS / proxy hardening (Render terminates TLS at proxy)
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
if not DEBUG:
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
    USE_X_FORWARDED_HOST = True
    SECURE_SSL_REDIRECT = _env_bool("SECURE_SSL_REDIRECT", default=True)
    SECURE_HSTS_SECONDS = int(os.getenv("SECURE_HSTS_SECONDS", "31536000"))
    SECURE_HSTS_INCLUDE_SUBDOMAINS = _env_bool("SECURE_HSTS_INCLUDE_SUBDOMAINS", default=True)
    SECURE_HSTS_PRELOAD = _env_bool("SECURE_HSTS_PRELOAD", default=True)
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_CONTENT_TYPE_NOSNIFF = True
    SECURE_REFERRER_POLICY = "same-origin"
    X_FRAME_OPTIONS = "DENY"
