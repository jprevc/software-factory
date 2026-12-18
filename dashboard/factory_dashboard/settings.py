"""Django settings for the factory dashboard."""

import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent

# LAN/Tailscale only (docs/adr/0013), one Owner: no auth app, no login. OwnerMiddleware gates identity (the proxy's verified Tailscale login); the canonical-host middleware gates Host.
SECRET_KEY = "factory-dashboard-lan-only-no-sessions-no-secrets"
DEBUG = os.environ.get("FACTORY_DASHBOARD_DEBUG") == "1"
ALLOWED_HOSTS = ["*"]

# The secret that signs GitHub's notifications; unset, every notification is refused.
NOTIFY_SECRET = (Path(os.environ["FACTORY_NOTIFY_SECRET_FILE"]).read_text().strip() if os.environ.get("FACTORY_NOTIFY_SECRET_FILE") else os.environ.get("FACTORY_NOTIFY_SECRET", ""))
CANONICAL_HOST = os.environ.get("FACTORY_CANONICAL_HOST") or "bosgame:8600"  # host.env sets it (docs/setup.md)

# The Owner's Tailscale login, which the trusted proxy (Tailscale Serve) sets in Tailscale-User-Login; unset means nobody is let in (docs/setup.md).
OWNER_LOGIN = os.environ.get("FACTORY_OWNER_LOGIN") or ""
TRUSTED_PROXIES = {a.strip() for a in (os.environ.get("FACTORY_TRUSTED_PROXIES") or "127.0.0.1,::1").split(",") if a.strip()}

INSTALLED_APPS = [
    "django.contrib.staticfiles",
    "core",
]

MIDDLEWARE = [
    "core.middleware.OwnerMiddleware",
    "core.middleware.CanonicalHostMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.middleware.common.CommonMiddleware",
]

ROOT_URLCONF = "factory_dashboard.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "APP_DIRS": True,
        "OPTIONS": {"context_processors": ["django.template.context_processors.request"]},
    }
]

WSGI_APPLICATION = "factory_dashboard.wsgi.application"


def _database_path() -> str:
    override = os.environ.get("FACTORY_DASHBOARD_DB")
    if override:
        return override
    state = Path.home() / ".local" / "state" / "factory-dashboard"
    state.mkdir(parents=True, exist_ok=True)
    return str(state / "db.sqlite3")


# No ATOMIC_REQUESTS: a request takes a write lock only when it writes.
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": _database_path(),
        "OPTIONS": {
            "init_command": "PRAGMA journal_mode=WAL; PRAGMA synchronous=NORMAL;",
            "transaction_mode": "IMMEDIATE",
            "timeout": 20,
        },
    }
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

USE_TZ = True
TIME_ZONE = "UTC"

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"
STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}
