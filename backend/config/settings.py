from __future__ import annotations

import os
import sys
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env", override=False)

IS_TESTING = (
    "pytest" in sys.modules
    or os.environ.get("DJANGO_TESTING", "").lower() in {"1", "true"}
)

DEBUG = os.environ.get("DEBUG", "false").lower() in {"1", "true", "yes"}

_secret = os.environ.get("DJANGO_SECRET_KEY", "").strip()
if not _secret:
    if DEBUG or IS_TESTING:
        _secret = "dev-insecure-secret-key"
    else:
        raise ImproperlyConfigured(
            "DJANGO_SECRET_KEY must be set when DEBUG is false."
        )
SECRET_KEY = _secret

_raw_hosts = os.environ.get("ALLOWED_HOSTS", "localhost,127.0.0.1")
ALLOWED_HOSTS = [h.strip() for h in _raw_hosts.split(",") if h.strip()]
_render_host = os.environ.get("RENDER_EXTERNAL_HOSTNAME", "").strip()
if _render_host and _render_host not in ALLOWED_HOSTS:
    ALLOWED_HOSTS.append(_render_host)

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "corsheaders",
    "rest_framework",
    "trucking",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.middleware.gzip.GZipMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"

DATABASES = {
    "default": {
        "ENGINE": "django.db.backends.sqlite3",
        "NAME": os.environ.get("SQLITE_PATH", str(BASE_DIR / "db.sqlite3")),
    }
}

REDIS_URL = os.environ.get("REDIS_URL", "").strip()
if IS_TESTING:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.locmem.LocMemCache",
            "LOCATION": "trucking-test-cache",
        }
    }
elif REDIS_URL:
    CACHES = {
        "default": {
            "BACKEND": "django_redis.cache.RedisCache",
            "LOCATION": REDIS_URL,
            "OPTIONS": {
                "CLIENT_CLASS": "django_redis.client.DefaultClient",
                "IGNORE_EXCEPTIONS": True,
                "SOCKET_CONNECT_TIMEOUT": 2,
                "SOCKET_TIMEOUT": 2,
            },
        }
    }
else:
    CACHES = {
        "default": {
            "BACKEND": "django.core.cache.backends.db.DatabaseCache",
            "LOCATION": "trucking_cache",
        }
    }

CORS_ALLOWED_ORIGINS = [
    origin.strip().rstrip("/")
    for origin in os.environ.get(
        "CORS_ALLOWED_ORIGINS",
        "http://localhost:5173,http://127.0.0.1:5173",
    ).split(",")
    if origin.strip()
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

REST_FRAMEWORK = {
    "DEFAULT_RENDERER_CLASSES": [
        "rest_framework.renderers.JSONRenderer",
    ],
    "DEFAULT_PARSER_CLASSES": [
        "rest_framework.parsers.JSONParser",
    ],
}

# Routing, Weather & Domain Settings
FORECAST_HORIZON_DAYS = int(os.environ.get("FORECAST_HORIZON_DAYS", "16"))
HEATMAP_HORIZON_HOURS = 48
WIND_BASIS = os.environ.get("WIND_BASIS", "gust_max")
if WIND_BASIS not in {"gust_max", "sustained"}:
    raise ValueError(f"WIND_BASIS must be 'gust_max' or 'sustained', got {WIND_BASIS!r}")

ORS_API_KEY = os.environ.get("ORS_API_KEY", "").strip().strip('"').strip("'")
ORS_BASE_URL = os.environ.get(
    "ORS_BASE_URL", "https://api.heigit.org/openrouteservice"
).strip().rstrip("/")
ORS_GEOCODE_BASE_URL = os.environ.get(
    "ORS_GEOCODE_BASE_URL", "https://api.heigit.org/pelias/v1"
).strip().rstrip("/")

# Cache, Rate Limiting & Singleflight Settings
ORS_ROUTE_CACHE_TTL_SECONDS = int(
    os.environ.get("ORS_ROUTE_CACHE_TTL_SECONDS", str(24 * 3600))
)
ORS_GEOCODE_CACHE_TTL_SECONDS = int(
    os.environ.get("ORS_GEOCODE_CACHE_TTL_SECONDS", str(30 * 24 * 3600))
)
ORS_DIRECTIONS_RPM = int(os.environ.get("ORS_DIRECTIONS_RPM", "35"))
ORS_GEOCODE_RPM = int(os.environ.get("ORS_GEOCODE_RPM", "90"))
ORS_PROVIDER_DIRECTIONS_RPM = 40
ORS_PROVIDER_DIRECTIONS_QUOTA = 2000
ORS_PROVIDER_GEOCODE_RPM = 100
ORS_PROVIDER_GEOCODE_QUOTA = 3000
ORS_MAX_DIRECTIONS_VARIANTS = int(os.environ.get("ORS_MAX_DIRECTIONS_VARIANTS", "2"))
ORS_SINGLEFLIGHT_WAIT_SECONDS = float(
    os.environ.get("ORS_SINGLEFLIGHT_WAIT_SECONDS", "25.0")
)
ORS_SINGLEFLIGHT_LOCK_SECONDS = int(
    os.environ.get("ORS_SINGLEFLIGHT_LOCK_SECONDS", "35")
)
USAGE_DASHBOARD_TOKEN = os.environ.get("USAGE_DASHBOARD_TOKEN", "").strip()

CONNECT_TIMEOUT_SECONDS = float(os.environ.get("CONNECT_TIMEOUT_SECONDS", "5.0"))
ORS_TIMEOUT_SECONDS = float(os.environ.get("ORS_TIMEOUT_SECONDS", "30.0"))
ORS_TOTAL_BUDGET_SECONDS = float(os.environ.get("ORS_TOTAL_BUDGET_SECONDS", "45.0"))
OPEN_METEO_TIMEOUT_SECONDS = float(os.environ.get("OPEN_METEO_TIMEOUT_SECONDS", "15.0"))
PROVIDER_TIMEOUT_SECONDS = float(os.environ.get("PROVIDER_TIMEOUT_SECONDS", "15.0"))
