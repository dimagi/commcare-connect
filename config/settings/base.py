"""
Base settings to build other settings files upon.
"""

from pathlib import Path

import environ

BASE_DIR = Path(__file__).resolve(strict=True).parent.parent.parent
# commcare_connect/
APPS_DIR = BASE_DIR / "commcare_connect"

env = environ.Env()

env.read_env(str(BASE_DIR / ".env"))

# GENERAL
# ------------------------------------------------------------------------------
DEBUG = env.bool("DJANGO_DEBUG", False)
TIME_ZONE = "UTC"
LANGUAGE_CODE = "en-us"
SITE_ID = 1
USE_I18N = True
USE_TZ = True
LOCALE_PATHS = [str(BASE_DIR / "locale")]

# DATABASES
# ------------------------------------------------------------------------------
DATABASES = {
    "default": env.db(
        "DATABASE_URL",
        default="postgres:///commcare_connect",
    ),
}
DATABASES["default"]["ENGINE"] = "django.contrib.gis.db.backends.postgis"

# DATABASES staging/production
# ------------------------------------------------------------------------------
if env("RDS_HOSTNAME", default=None):
    DATABASES = {
        "default": {
            "ENGINE": "django.contrib.gis.db.backends.postgis",
            "NAME": env("RDS_DB_NAME"),
            "USER": env("RDS_USERNAME"),
            "PASSWORD": env("RDS_PASSWORD"),
            "HOST": env("RDS_HOSTNAME"),
            "PORT": env("RDS_PORT"),
        }
    }

SECONDARY_DB_ALIAS = None
if env("SECONDARY_DATABASE_URL", default=None):
    SECONDARY_DB_ALIAS = "secondary"
    DATABASES[SECONDARY_DB_ALIAS] = env.db("SECONDARY_DATABASE_URL")
    DATABASES[SECONDARY_DB_ALIAS]["ENGINE"] = "django.contrib.gis.db.backends.postgis"
    DATABASE_ROUTERS = ["commcare_connect.multidb.db_router.ConnectDatabaseRouter"]

DATABASES["default"]["ATOMIC_REQUESTS"] = True
DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"


# URLS
# ------------------------------------------------------------------------------
ROOT_URLCONF = "config.urls"
WSGI_APPLICATION = "config.wsgi.application"

# APPS
# ------------------------------------------------------------------------------
DJANGO_APPS = [
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.sites",
    "django.contrib.messages",
    "whitenoise.runserver_nostatic",
    "config.apps.StaticFilesConfig",
    "django.contrib.humanize",  # Handy template tags
    "django.contrib.admin",
    "django.contrib.gis",
    "django.forms",
]
THIRD_PARTY_APPS = [
    "crispy_forms",
    "crispy_tailwind",
    "allauth",
    "allauth.account",
    "allauth.socialaccount",
    "django_celery_beat",
    "rest_framework",
    "rest_framework.authtoken",
    "corsheaders",
    "drf_spectacular",
    "oauth2_provider",
    "django_tables2",
    "waffle",
    "pghistory",
    "pgtrigger",  # added for pghistory
    "vectortiles",
    "health_check",
]

LOCAL_APPS = [
    "commcare_connect.audit",
    "commcare_connect.commcarehq_provider",
    "commcare_connect.ocs_provider",
    "commcare_connect.commcarehq",
    "commcare_connect.data_export",
    "commcare_connect.flags",
    "commcare_connect.form_receiver",
    "commcare_connect.multidb",
    "commcare_connect.opportunity",
    "commcare_connect.organization",
    "commcare_connect.program",
    "commcare_connect.reports",
    "commcare_connect.solicitation",
    "commcare_connect.users",
    "commcare_connect.web",
    "commcare_connect.microplanning",
    "commcare_connect.prelogin",
]
INSTALLED_APPS = DJANGO_APPS + THIRD_PARTY_APPS + LOCAL_APPS

# MIGRATIONS
# ------------------------------------------------------------------------------
MIGRATION_MODULES = {"sites": "commcare_connect.contrib.sites.migrations"}

# AUTHENTICATION
# ------------------------------------------------------------------------------
AUTHENTICATION_BACKENDS = [
    "django.contrib.auth.backends.ModelBackend",
    "allauth.account.auth_backends.AuthenticationBackend",
]
AUTH_USER_MODEL = "users.User"
LOGIN_REDIRECT_URL = "users:redirect"
LOGIN_URL = "account_login"

# PASSWORDS
# ------------------------------------------------------------------------------
PASSWORD_HASHERS = [
    "django.contrib.auth.hashers.Argon2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2PasswordHasher",
    "django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher",
    "django.contrib.auth.hashers.BCryptSHA256PasswordHasher",
]
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

# MIDDLEWARE
# ------------------------------------------------------------------------------
MIDDLEWARE = [
    "commcare_connect.utils.middleware.SecurityHeadersMiddleware",
    "django.middleware.security.SecurityMiddleware",
    "corsheaders.middleware.CorsMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "commcare_connect.utils.middleware.NoStoreCacheMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.locale.LocaleMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django_htmx.middleware.HtmxMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "allauth.account.middleware.AccountMiddleware",
    "commcare_connect.users.middleware.OrganizationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
    "commcare_connect.utils.middleware.CustomErrorHandlingMiddleware",
    "commcare_connect.utils.middleware.CurrentVersionMiddleware",
    "waffle.middleware.WaffleMiddleware",
    "commcare_connect.utils.middleware.CustomPGHistoryMiddleware",
]

# STATIC
# ------------------------------------------------------------------------------
STATIC_ROOT = str(BASE_DIR / "staticfiles")
STATIC_URL = "/static/"
STATICFILES_DIRS = [str(APPS_DIR / "static")]

STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.FileSystemStorage"},
    "staticfiles": {"BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage"},
}
WHITENOISE_MANIFEST_STRICT = False  # don't 500 on missing staticfiles
# django-weasyprint's URL fetcher serves anything under STATIC_URL/MEDIA_URL straight from disk, but
# only for `file:` URLs. Without this the PDF views fall back to the request's host, so WeasyPrint
# fetches `{% static %}` assets over HTTP from the server that is rendering it.
WEASYPRINT_BASEURL = "file://"

# MEDIA
# ------------------------------------------------------------------------------
MEDIA_ROOT = str(APPS_DIR / "media")
MEDIA_URL = "/media/"
# Largest request body Django will load into memory. DRF 3.18 reads JSON and form bodies through
# request.body, so this also caps API payloads such as work area bulk uploads and HQ form submissions.
DATA_UPLOAD_MAX_MEMORY_SIZE = 10 * 1024 * 1024  # 10 MB

# TEMPLATES
# ------------------------------------------------------------------------------
TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [str(APPS_DIR / "templates")],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.template.context_processors.i18n",
                "django.template.context_processors.media",
                "django.template.context_processors.static",
                "django.template.context_processors.tz",
                "django.contrib.messages.context_processors.messages",
                "commcare_connect.users.context_processors.allauth_settings",
                "commcare_connect.web.context_processors.page_settings",
                "commcare_connect.web.context_processors.gtm_context",
                "commcare_connect.web.context_processors.chat_widget_context",
                "commcare_connect.web.context_processors.session_tracking_context",
                "commcare_connect.web.context_processors.hubspot_context",
            ],
        },
    }
]

FORM_RENDERER = "django.forms.renderers.TemplatesSetting"
CRISPY_TEMPLATE_PACK = "tailwind"
CRISPY_ALLOWED_TEMPLATE_PACKS = "tailwind"

# FIXTURES
# ------------------------------------------------------------------------------
FIXTURE_DIRS = (str(APPS_DIR / "fixtures"),)

# SECURITY
# ------------------------------------------------------------------------------
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = True
CSRF_USE_SESSIONS = True
CSRF_FAILURE_VIEW = "config.views.csrf_failure"
X_FRAME_OPTIONS = "DENY"

# EMAIL
# ------------------------------------------------------------------------------
EMAIL_BACKEND = env(
    "DJANGO_EMAIL_BACKEND",
    default="django.core.mail.backends.console.EmailBackend",
)
EMAIL_TIMEOUT = 5
DEFAULT_FROM_EMAIL = env(
    "DJANGO_DEFAULT_FROM_EMAIL",
    default="CommCare Connect <noreply@commcare-connect.org>",
)
SERVER_EMAIL = env("DJANGO_SERVER_EMAIL", default=DEFAULT_FROM_EMAIL)
EMAIL_SUBJECT_PREFIX = env(
    "DJANGO_EMAIL_SUBJECT_PREFIX",
    default="[Connect]",
)

# ADMIN
# ------------------------------------------------------------------------------
ADMIN_URL = env("DJANGO_ADMIN_URL", default="admin/")
ADMINS = [("""Dimagi""", "dimagi@commcare-connect.org")]
MANAGERS = ADMINS

# LOGGING
# ------------------------------------------------------------------------------
LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {
        "verbose": {
            "format": "%(levelname)s %(asctime)s %(name)s %(message)s",
        },
    },
    "handlers": {
        "console": {
            "level": "DEBUG",
            "class": "logging.StreamHandler",
            "formatter": "verbose",
        },
        "null": {
            "class": "logging.NullHandler",
        },
    },
    "root": {"level": "INFO", "handlers": ["console"]},
    "loggers": {
        "django.template": {
            "handlers": ["console"],
            "level": env("DJANGO_TEMPLATE_LOG_LEVEL", default="WARN"),
            "propagate": False,
        },
        "django.security.DisallowedHost": {
            "handlers": ["null"],
            "propagate": False,
        },
        # WeasyPrint logs each rendering step at INFO, several lines per PDF. Its real problems
        # (unloadable assets, bad CSS) go to the `weasyprint` logger and still show.
        "weasyprint.progress": {"level": "WARNING"},
    },
}

# Health checks
# ------------------------------------------------------------------------------
# Tokens accepted by /status/ as an Authorization: Bearer header or ?token=. Empty leaves the endpoint
# open. See commcare_connect/health/README.md.
HEALTH_CHECK_TOKENS = env.list("HEALTH_CHECK_TOKENS", default=[])

# Celery
# ------------------------------------------------------------------------------
if USE_TZ:
    CELERY_TIMEZONE = TIME_ZONE
CELERY_BROKER_URL = env("CELERY_BROKER_URL", default="redis://localhost:6379/0")
CELERY_RESULT_BACKEND = CELERY_BROKER_URL
CELERY_BROKER_TRANSPORT_OPTIONS = {
    "socket_keepalive": True,
    "health_check_interval": 30,
}
CELERY_RESULT_EXTENDED = True
CELERY_RESULT_BACKEND_ALWAYS_RETRY = True
CELERY_RESULT_BACKEND_MAX_RETRIES = 10
CELERY_ACCEPT_CONTENT = ["json"]
CELERY_TASK_SERIALIZER = "json"
CELERY_RESULT_SERIALIZER = "json"
# CELERY_TASK_TIME_LIMIT = 5 * 60
# CELERY_TASK_SOFT_TIME_LIMIT = 60
CELERY_BEAT_SCHEDULER = "django_celery_beat.schedulers:DatabaseScheduler"
CELERY_WORKER_SEND_TASK_EVENTS = True
CELERY_TASK_SEND_SENT_EVENT = True
CELERY_TASK_TRACK_STARTED = True

# django-allauth
# ------------------------------------------------------------------------------
ACCOUNT_ALLOW_REGISTRATION = env.bool("DJANGO_ACCOUNT_ALLOW_REGISTRATION", True)
ACCOUNT_LOGIN_METHODS = {"username", "email"}
ACCOUNT_SIGNUP_FIELDS = ["username", "email*", "password1*", "password2*"]
# ensures that user display is resolved from the user.__str__ method
ACCOUNT_USER_DISPLAY = str
ACCOUNT_USER_MODEL_USERNAME_FIELD = "username"
ACCOUNT_EMAIL_VERIFICATION = "mandatory"
ACCOUNT_ADAPTER = "commcare_connect.users.adapters.AccountAdapter"
ACCOUNT_FORMS = {"signup": "commcare_connect.users.forms.UserSignupForm"}
SOCIALACCOUNT_ADAPTER = "commcare_connect.users.adapters.SocialAccountAdapter"
SOCIALACCOUNT_FORMS = {"signup": "commcare_connect.users.forms.UserSocialSignupForm"}
SOCIALACCOUNT_STORE_TOKENS = True
# Bots that fill in this off-screen signup field get the "verification sent" page and no account.
ACCOUNT_SIGNUP_FORM_HONEYPOT_FIELD = "website"
# Never mail an address that has no account (anyone can type any address into the reset form).
ACCOUNT_EMAIL_UNKNOWN_ACCOUNTS = False
# Merged over allauth's defaults. One action can't carry two limits on the same key (they share a cache entry),
# hence the extra "send_mail" action, which AccountAdapter.send_mail applies to every account mail.
ACCOUNT_RATE_LIMITS = {
    "reset_password": "20/m/ip,3/h/key",
    "send_mail": "10/d/key",
}
# Proxies that append to X-Forwarded-For before Django; 0 keys allauth's per-IP limits on REMOTE_ADDR instead.
ALLAUTH_TRUSTED_PROXY_COUNT = env.int("ALLAUTH_TRUSTED_PROXY_COUNT", default=0)

# django-rest-framework
# -------------------------------------------------------------------------------
REST_FRAMEWORK = {
    "DEFAULT_AUTHENTICATION_CLASSES": (
        "oauth2_provider.contrib.rest_framework.OAuth2Authentication",
        "rest_framework.authentication.SessionAuthentication",
    ),
    "DEFAULT_PERMISSION_CLASSES": ("rest_framework.permissions.IsAuthenticated",),
    # No BrowsableAPIRenderer outside local dev: its pages load DRF's bundled Bootstrap 3, which is end-of-life.
    "DEFAULT_RENDERER_CLASSES": ("rest_framework.renderers.JSONRenderer",),
    "DEFAULT_SCHEMA_CLASS": "drf_spectacular.openapi.AutoSchema",
    "DEFAULT_VERSIONING_CLASS": "rest_framework.versioning.AcceptHeaderVersioning",
    # DRF 3.18 reports many=True errors as {index: errors}; keep the list shape API clients rely on.
    "LIST_SERIALIZER_ERRORS_AS_DICT": False,
    "DEFAULT_VERSION": "1.0",
    "ALLOWED_VERSIONS": ["1.0", "2.0"],
    "EXCEPTION_HANDLER": "commcare_connect.utils.exceptions.drf_permission_denied_handler",
}

CORS_URLS_REGEX = r"^/api/.*$"

SPECTACULAR_SETTINGS = {
    "TITLE": "CommCare Connect API",
    "DESCRIPTION": "Documentation of API endpoints of CommCare Connect",
    "VERSION": "1.0.0",
}

CACHES = {
    "default": {
        "BACKEND": "django_redis.cache.RedisCache",
        "LOCATION": env("REDIS_URL", default="redis://localhost:6379/0"),
        "OPTIONS": {
            "CLIENT_CLASS": "django_redis.client.DefaultClient",
            "IGNORE_EXCEPTIONS": True,
        },
    }
}

DJANGO_TABLES2_TEMPLATE = "base_table.html"
DJANGO_TABLES2_TABLE_ATTRS = {
    "class": "table table-bordered mb-0",
    "thead": {
        "class": "",
    },
    "tfoot": {
        "class": "table-light fw-bold",
    },
}

# ------------------------------------------------------------------------------
# CommCare Connect Settings...
# ------------------------------------------------------------------------------
# HQ integration settings
COMMCARE_HQ_URL = env("COMMCARE_HQ_URL", default="https://staging.commcarehq.org")

# Open Chat Studio (OCS) integration settings
OCS_BASE_URL = env("OCS_BASE_URL", default="https://www.openchatstudio.com")

# ConnectID integration settings
CONNECTID_URL = env("CONNECTID_URL", default="http://localhost:8080")

CONNECTID_CLIENT_ID = env("cid_client_id", default="")
CONNECTID_CLIENT_SECRET = env("cid_client_secret", default="")

# OAuth Settings
CONNECTID_CREDENTIALS_CLIENT_ID = env("CONNECTID_CREDENTIALS_CLIENT_ID", default="")
CONNECTID_CREDENTIALS_CLIENT_SECRET = env("CONNECTID_CREDENTIALS_CLIENT_SECRET", default="")
OAUTH2_PROVIDER = {
    "ACCESS_TOKEN_EXPIRE_SECONDS": 1209600,  # seconds in two weeks
    "RESOURCE_SERVER_INTROSPECTION_URL": f"{CONNECTID_URL}/o/introspect/",
    "RESOURCE_SERVER_INTROSPECTION_CREDENTIALS": (
        CONNECTID_CLIENT_ID,
        CONNECTID_CLIENT_SECRET,
    ),
    "SCOPES": {
        "openid": "OpenID Connect scope",
        "read": "Read scope",
        "write": "Write scope",
        "export": "Allow exporting data to other platforms using export API's.",
    },
    "OAUTH2_VALIDATOR_CLASS": "commcare_connect.users.oauth2_validator.CustomOAuth2Validator",
    "OIDC_ENABLED": True,
    # PEM private key for signing RS256 ID tokens; /o/.well-known/jwks.json publishes its public key.
    # Env files can't hold multi-line values, so newlines may be written as a literal "\n".
    # Without it, RS256 applications can't be issued ID tokens: flows that would issue one return
    # invalid_scope. Requesting openid for /o/userinfo/ still works.
    "OIDC_RSA_PRIVATE_KEY": env.str("OIDC_RSA_PRIVATE_KEY", default="", multiline=True),
}
OAUTH2_PROVIDER_APPLICATION_MODEL = "oauth2_provider.Application"


# Twilio settings
TWILIO_ACCOUNT_SID = env("TWILIO_SID", default=None)
TWILIO_AUTH_TOKEN = env("TWILIO_TOKEN", default=None)
TWILIO_MESSAGING_SERVICE = env("TWILIO_MESSAGING_SERVICE", default=None)
MAPBOX_TOKEN = env("MAPBOX_TOKEN", default=None)

OPEN_EXCHANGE_RATES_API_ID = env("OPEN_EXCHANGE_RATES_API_ID", default=None)

# Jira Service Management: Finance payment requests are raised on the dimagi-operations site
# by an Atlassian service account using an OAuth 2.0 client credential.
JIRA_SERVICE_DESK_CLIENT_ID = env("JIRA_SERVICE_DESK_CLIENT_ID", default=None)
JIRA_SERVICE_DESK_CLIENT_SECRET = env("JIRA_SERVICE_DESK_CLIENT_SECRET", default=None)
JIRA_SERVICE_DESK_CLOUD_ID = env("JIRA_SERVICE_DESK_CLOUD_ID", default="811411a5-569c-4f1d-be86-7a1333077196")
# Local development only (see local.py): fake the service desk instead of raising real tickets.
JIRA_SERVICE_DESK_DRY_RUN = ""
JIRA_SERVICE_DESK_DRY_RUN_DELAY = 0

# Waffle Settings
WAFFLE_FLAG_MODEL = "flags.Flag"
WAFFLE_CREATE_MISSING_FLAGS = True

WAFFLE_CREATE_MISSING_SWITCHES = True

GTM_ID = env("GTM_ID", default="")
GA_MEASUREMENT_ID = env("GA_MEASUREMENT_ID", default="")
GA_API_SECRET = env("GA_API_SECRET", default="")

# Chatbot Widget Settings
CHATBOT_ID = env("CHATBOT_ID", default="")
CHATBOT_EMBED_KEY = env("CHATBOT_EMBED_KEY", default="")

# LiveSession Settings
LIVESESSION_APP_ID = env("LIVESESSION_APP_ID", default="")

# HubSpot Settings
HUBSPOT_API_ID = env("HUBSPOT_API_ID", default="")

# Marketing site: only the production load balancer routes /public/* to it, so the old
# marketing URLs here redirect there only when this is on (see prelogin/urls.py).
MARKETING_SITE_ENABLED = env.bool("MARKETING_SITE_ENABLED", default=False)
