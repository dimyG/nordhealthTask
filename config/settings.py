"""Django and DRF settings for the idempotent bulk import prototype."""

from pathlib import Path

# Build paths relative to the project root directory.
BASE_DIR = Path(__file__).resolve().parent.parent

# Prototype development secret key; replace via environment variable in production.
SECRET_KEY = "django-insecure-prototype-idempotent-bulk-import-key"

DEBUG = True

ALLOWED_HOSTS = ["*"]

# Register core Django apps, DRF (Django REST Framework), and our imports app.
INSTALLED_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.staticfiles",
    "rest_framework",
    "imports.apps.ImportsConfig",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.common.CommonMiddleware",
]

ROOT_URLCONF = "config.urls"

# Enable template discovery so DRF's Browsable API renders cleanly.
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

# Configure SQLite with IMMEDIATE transactions (acquires write lock at transaction start)
# and a file-backed test database so concurrent threads test real WAL file locking.
DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": BASE_DIR / "db.sqlite3",
        "OPTIONS": {
            "timeout": 20,
            "transaction_mode": "IMMEDIATE",
        },
        "TEST": {
            "NAME": BASE_DIR / "test_db.sqlite3",
        },
    }
}

# Disable session authentication so stateless API POST requests do not require CSRF tokens.
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": [],
}

LANGUAGE_CODE = "en-us"

TIME_ZONE = "UTC"

USE_I18N = True

USE_TZ = True

STATIC_URL = "static/"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"
