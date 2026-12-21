"""Django settings. Every value comes from the environment (see .env.example); defaults target
the local docker compose stack so `make test` works without a .env file."""

from pathlib import Path

import environ

BASE_DIR = Path(__file__).resolve().parent.parent
REPO_ROOT = BASE_DIR.parent

env = environ.Env()
environ.Env.read_env(REPO_ROOT / ".env", overwrite=False)

DEBUG = env.bool("DJANGO_DEBUG", default=False)
SECRET_KEY = env("DJANGO_SECRET_KEY", default="dev-only-insecure-key" if DEBUG else None)
if not SECRET_KEY:
    from django.core.exceptions import ImproperlyConfigured

    raise ImproperlyConfigured("DJANGO_SECRET_KEY must be set when DJANGO_DEBUG is false")
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=["localhost", "127.0.0.1"])
CSRF_TRUSTED_ORIGINS = env.list("DJANGO_CSRF_TRUSTED_ORIGINS", default=["http://localhost:5173"])

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "ninja",
    "channels",
    "core",
    "accounts",
    "workspaces",
    "projects",
    "brandkits",
    "assets",
    "studio",
    "scenes",
    "renders",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"
ASGI_APPLICATION = "config.asgi.application"
WSGI_APPLICATION = "config.wsgi.application"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

DATABASES = {
    "default": env.db("DATABASE_URL", default="postgres://adgen:adgen@localhost:5432/adgen"),
}
DATABASES["default"]["CONN_MAX_AGE"] = env.int("DB_CONN_MAX_AGE", default=0)

REDIS_URL = env("REDIS_URL", default="redis://localhost:6379/0")
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.redis.RedisCache",
        "LOCATION": REDIS_URL,
        "KEY_PREFIX": env("CACHE_KEY_PREFIX", default="adgen"),
    }
}

AUTH_USER_MODEL = "accounts.User"
# Argon2id first: new passwords use it. The others stay listed only so older hashes still
# verify, and are re-hashed to Argon2 on the user's next successful login.
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
    "django.contrib.auth.hashers.ScryptPasswordHasher",
]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {
        "NAME": "django.contrib.auth.password_validation.MinimumLengthValidator",
        "OPTIONS": {"min_length": 10},
    },
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
SESSION_COOKIE_SECURE = env.bool("SESSION_COOKIE_SECURE", default=not DEBUG)
CSRF_COOKIE_SECURE = env.bool("CSRF_COOKIE_SECURE", default=not DEBUG)
CSRF_COOKIE_HTTPONLY = False  # the SPA reads it to send X-CSRFToken

LANGUAGE_CODE = "en-us"
TIME_ZONE = "UTC"
USE_I18N = True
USE_TZ = True

STATIC_URL = "static/"
STATIC_ROOT = REPO_ROOT / "staticfiles"
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# --- API -----------------------------------------------------------------
LOGIN_THROTTLE_RATE = env("LOGIN_THROTTLE_RATE", default="5/m")
NINJA_PAGINATION_PER_PAGE = 50

# --- Object storage (Azure Blob; Azurite locally) ------------------------
AZURITE_DEV_CONNECTION_STRING = (
    "DefaultEndpointsProtocol=http;AccountName=devstoreaccount1;"
    "AccountKey=Eby8vdM02xNOcqFlqUwJPLlmEtlCDXJ1OUzFT50uSRZ6IFsuFq2UVErCz4I6tq/K1SZFPTOtr/KBHBeksoGMGw==;"
    "BlobEndpoint=http://127.0.0.1:10000/devstoreaccount1;"
)  # Azurite's published well-known dev key; not a secret.
AZURE_STORAGE_CONNECTION_STRING = env(
    "AZURE_STORAGE_CONNECTION_STRING", default=AZURITE_DEV_CONNECTION_STRING
)
AZURE_STORAGE_CONTAINER = env("AZURE_STORAGE_CONTAINER", default="adgen-assets")
STORAGE_CORS_ORIGINS = env.list("STORAGE_CORS_ORIGINS", default=["http://localhost:5173"])
UPLOAD_SAS_TTL_SECONDS = env.int("UPLOAD_SAS_TTL_SECONDS", default=15 * 60)
DOWNLOAD_SAS_TTL_SECONDS = env.int("DOWNLOAD_SAS_TTL_SECONDS", default=10 * 60)
MB = 1024 * 1024
ASSET_MAX_BYTES = {
    "image": env.int("ASSET_MAX_IMAGE_MB", default=20) * MB,
    "logo": env.int("ASSET_MAX_LOGO_MB", default=5) * MB,
    "video": env.int("ASSET_MAX_VIDEO_MB", default=500) * MB,
    "audio": env.int("ASSET_MAX_AUDIO_MB", default=50) * MB,
}

# --- Temporal / RabbitMQ -------------------------------------------------
TEMPORAL_ADDRESS = env("TEMPORAL_ADDRESS", default="localhost:7233")
TEMPORAL_NAMESPACE = env("TEMPORAL_NAMESPACE", default="default")
TEMPORAL_SYSTEM_TASK_QUEUE = env("TEMPORAL_SYSTEM_TASK_QUEUE", default="system")
AMQP_URL = env("AMQP_URL", default="amqp://adgen:adgen@localhost:5672/")
DOMAIN_EVENTS_EXCHANGE = env("DOMAIN_EVENTS_EXCHANGE", default="domain")

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {"console": {"class": "logging.StreamHandler"}},
    "root": {"handlers": ["console"], "level": env("LOG_LEVEL", default="INFO")},
    "loggers": {"azure": {"level": "WARNING"}},  # the SDK logs every HTTP call at INFO
}

# --- Studio (M2) ---------------------------------------------------------------------------------
MVP_ASPECT_RATIO = env("MVP_ASPECT_RATIO", default="9:16")
# Interim spend guard until credits (M5): generation jobs per user per rolling 24h.
STUDIO_MAX_JOBS_PER_USER_PER_DAY = env.int("STUDIO_MAX_JOBS_PER_USER_PER_DAY", default=50)
STUDIO_GENERATION_THROTTLE_RATE = env("STUDIO_GENERATION_THROTTLE_RATE", default="10/m")

# --- Realtime (Channels) -------------------------------------------------------------------------
# Pub/sub layer: one Redis publish per group, delivered locally per process (architecture §6).
CHANNEL_LAYERS = {
    "default": {
        "BACKEND": "channels_redis.pubsub.RedisPubSubChannelLayer",
        "CONFIG": {"hosts": [REDIS_URL], "prefix": env("CHANNELS_PREFIX", default="adgen")},
    }
}
WS_RELAY_QUEUE = env("WS_RELAY_QUEUE", default="ws-relay")

# --- Scenes (M3) ---------------------------------------------------------------------------------
# Estimates only (shown on buttons); video cost is recorded from OpenRouter's usage.cost.
PRICE_IMAGE_USD = env.float("PRICE_IMAGE_USD", default=0.04)
PRICE_VIDEO_PER_SECOND_480P_USD = env.float("PRICE_VIDEO_PER_SECOND_480P_USD", default=0.05)
PRICE_VIDEO_PER_SECOND_768P_USD = env.float("PRICE_VIDEO_PER_SECOND_768P_USD", default=0.10)
# Global spend ceiling for OpenRouter video until credits ship (M5).
VIDEO_DAILY_SECONDS_CAP = env.int("VIDEO_DAILY_SECONDS_CAP", default=60)

# --- Final ad (M4) -------------------------------------------------------------------------------
# gpt-4o-mini-tts is billed per token; this per-character rate is an estimate for the UI and usage.
PRICE_TTS_PER_1K_CHARS_USD = env.float("PRICE_TTS_PER_1K_CHARS_USD", default=0.015)
