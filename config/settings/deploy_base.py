"""
Settings shared by the deployed environments. staging.py and production.py build on this file and hold
only what differs between them.
"""

import logging

from .base import *  # noqa
from .base import env

# GENERAL
# ------------------------------------------------------------------------------
SECRET_KEY = env("DJANGO_SECRET_KEY", default="")
ALLOWED_HOSTS = env.list("DJANGO_ALLOWED_HOSTS", default=[])

ALLOWED_CIDR_NETS = env.list("DJANGO_ALLOWED_CIDR_NETS", default=[])
# AllowCIDRMiddleware may raise an error view that renders a template requiring a CSRF token.
# With CSRF_USE_SESSIONS = True, the token is stored in the session,
# so this middleware must run after SessionMiddleware to ensure access.
session_middleware_index = MIDDLEWARE.index("django.contrib.sessions.middleware.SessionMiddleware")  # noqa: F405
MIDDLEWARE.insert(session_middleware_index + 1, "allow_cidr.middleware.AllowCIDRMiddleware")  # noqa: F405


DATABASES["default"]["CONN_MAX_AGE"] = env.int("CONN_MAX_AGE", default=60)  # noqa: F405

# SECURITY
# ------------------------------------------------------------------------------
# Currently has no effect: Traefik overwrites the load balancer's X-Forwarded-Proto with "http", so
# request.is_secure() is always False. HSTS is therefore sent by SecurityHeadersMiddleware, not SecurityMiddleware.
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = env.bool("DJANGO_SECURE_SSL_REDIRECT", default=False)
SESSION_COOKIE_SECURE = True
CSRF_COOKIE_SECURE = True
LANGUAGE_COOKIE_SECURE = True
# Raise in steps (60 -> 86400 -> 31536000): browsers cache the policy for max-age and it can't be withdrawn early
SECURE_HSTS_SECONDS = env.int("DJANGO_SECURE_HSTS_SECONDS", default=60)
SECURE_HSTS_INCLUDE_SUBDOMAINS = env.bool("DJANGO_SECURE_HSTS_INCLUDE_SUBDOMAINS", default=True)
SECURE_HSTS_PRELOAD = env.bool("DJANGO_SECURE_HSTS_PRELOAD", default=True)
SECURE_CONTENT_TYPE_NOSNIFF = env.bool("DJANGO_SECURE_CONTENT_TYPE_NOSNIFF", default=True)

# STORAGES
# ------------------------------------------------------------------------------
# https://django-storages.readthedocs.io/en/latest/backends/amazon-S3.html
INSTALLED_APPS += ["storages"]  # noqa: F405
AWS_STORAGE_BUCKET_NAME = env("DJANGO_AWS_STORAGE_BUCKET_NAME", default="commcare-connect-media")
# AWS_ACCESS_KEY_ID = env("DJANGO_AWS_ACCESS_KEY_ID")  # use IAM role instead
# AWS_SECRET_ACCESS_KEY = env("DJANGO_AWS_SECRET_ACCESS_KEY")  # use IAM role instead
AWS_QUERYSTRING_AUTH = False
# DO NOT change these unless you know what you're doing.
_AWS_EXPIRY = 60 * 60 * 24 * 7
AWS_S3_OBJECT_PARAMETERS = {
    "CacheControl": f"max-age={_AWS_EXPIRY}, s-maxage={_AWS_EXPIRY}, must-revalidate",
}
AWS_S3_MAX_MEMORY_SIZE = env.int(
    "DJANGO_AWS_S3_MAX_MEMORY_SIZE",
    default=100_000_000,  # 100MB
)
AWS_S3_REGION_NAME = env("AWS_DEFAULT_REGION", default=None)
AWS_S3_CUSTOM_DOMAIN = env("DJANGO_AWS_S3_CUSTOM_DOMAIN", default=None)
aws_s3_domain = AWS_S3_CUSTOM_DOMAIN or f"{AWS_STORAGE_BUCKET_NAME}.s3.amazonaws.com"
# ------------------------
# MEDIA
# ------------------------------------------------------------------------------
MEDIA_URL = f"https://{aws_s3_domain}/media/"
STORAGES["default"]["BACKEND"] = "commcare_connect.utils.storages.MediaRootS3Boto3Storage"  # noqa: F405

# Anymail
# ------------------------------------------------------------------------------
# https://anymail.readthedocs.io/en/stable/installation/#installing-anymail
INSTALLED_APPS += ["anymail"]
# https://anymail.readthedocs.io/en/stable/esps/amazon_ses/
ANYMAIL = {}

# Sentry
# ------------------------------------------------------------------------------
SENTRY_DSN = env("SENTRY_DSN", default="")
APP_RELEASE = env("APP_RELEASE", default=None)
if SENTRY_DSN:
    import sentry_sdk
    from sentry_sdk.integrations.celery import CeleryIntegration
    from sentry_sdk.integrations.django import DjangoIntegration
    from sentry_sdk.integrations.logging import LoggingIntegration, ignore_logger
    from sentry_sdk.integrations.redis import RedisIntegration

    from commcare_connect.utils.sentry import make_traces_sampler

    ignore_logger("django.security.DisallowedHost")
    sentry_logging = LoggingIntegration(
        level=logging.INFO,  # Capture info and above as breadcrumbs
        event_level=logging.ERROR,  # Send errors as events
    )
    integrations = [
        sentry_logging,
        DjangoIntegration(),
        # monitor_beat_tasks reports each periodic task run to Sentry Crons, so a run that
        # fails, times out or never starts raises an alert instead of failing silently.
        # Production only: staging would add a second, noisy set of monitors to the same project.
        CeleryIntegration(
            monitor_beat_tasks=env("DEPLOY_ENVIRONMENT", default="production") == "production",
            exclude_beat_tasks=[
                # Celery's built-in; with the Redis result backend it has nothing to clean up.
                r"^celery\.backend_cleanup$",
                # Runs hourly, so it would be the noisiest monitor for the least value.
                r"^update_solicitation_statuses$",
            ],
        ),
        RedisIntegration(),
    ]
    sentry_sdk.init(
        dsn=SENTRY_DSN,
        integrations=integrations,
        environment=env("DEPLOY_ENVIRONMENT", default="production"),
        release=APP_RELEASE,
        traces_sampler=make_traces_sampler(env.float("SENTRY_TRACES_SAMPLE_RATE", default=0.0)),
    )

# CommCareConnect
# ------------------------------------------------------------------------------
CSRF_TRUSTED_ORIGINS = ["https://*.127.0.0.1"] + env.list("CSRF_TRUSTED_ORIGINS", default=[])

ACCOUNT_DEFAULT_HTTP_PROTOCOL = "https"
