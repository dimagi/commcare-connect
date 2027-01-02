import platform

from .base import *  # noqa
from .base import env

# GENERAL
# ------------------------------------------------------------------------------
DEBUG = True
SECRET_KEY = env(
    "DJANGO_SECRET_KEY",
    default="5xpjGRDKKXRiO2u1AiwUT6fbl5iM89JkQ9lnMCJEhvW1JQvXdNroF2OMSe60KEcR",
)
ALLOWED_HOSTS = ["localhost", "0.0.0.0", "127.0.0.1"] + env.list("DJANGO_ALLOWED_HOSTS", default=[])
CSRF_TRUSTED_ORIGINS = ["https://*.127.0.0.1", "https://*.loca.lt"] + env.list("CSRF_TRUSTED_ORIGINS", default=[])

# django-debug-toolbar
# ------------------------------------------------------------------------------
INSTALLED_APPS += ["debug_toolbar"]  # noqa: F405
MIDDLEWARE += ["debug_toolbar.middleware.DebugToolbarMiddleware"]  # noqa: F405
DEBUG_TOOLBAR_CONFIG = {
    "DISABLE_PANELS": ["debug_toolbar.panels.redirects.RedirectsPanel"],
    "SHOW_TEMPLATE_CONTEXT": True,
}
INTERNAL_IPS = ["127.0.0.1", "10.0.2.2"]

# django-rest-framework
# ------------------------------------------------------------------------------
REST_FRAMEWORK["DEFAULT_RENDERER_CLASSES"] += ("rest_framework.renderers.BrowsableAPIRenderer",)  # noqa: F405

# django-allauth
# ------------------------------------------------------------------------------
ACCOUNT_EMAIL_VERIFICATION = "optional"

# Celery
# ------------------------------------------------------------------------------
# Tasks run inside the request by default, so no worker is needed. That also means the request
# blocks until the task finishes, which hides any progress UI. To exercise the real asynchronous
# flow, set CELERY_TASK_ALWAYS_EAGER=False in .env and run a worker:
#     celery -A config.celery_app worker -B -l info
CELERY_TASK_ALWAYS_EAGER = env.bool("CELERY_TASK_ALWAYS_EAGER", default=True)
CELERY_TASK_EAGER_PROPAGATES = True
# An eager task's result never reaches the result backend unless this is on. Pages that poll for
# a task by id, such as the exports, would otherwise wait forever on work that already finished.
CELERY_TASK_STORE_EAGER_RESULT = True

# CommCareConnect
# ------------------------------------------------------------------------------
# Fake the Finance Jira service desk so invoices can be "sent" without raising real tickets.
# "success" pretends every request is accepted; "reject", "timeout" and "unreachable" fail the
# create call the way Jira would. The delay (seconds) keeps the "sending" state on screen when
# tasks run on a worker.
JIRA_SERVICE_DESK_DRY_RUN = env("JIRA_SERVICE_DESK_DRY_RUN", default="")
JIRA_SERVICE_DESK_DRY_RUN_DELAY = env.int("JIRA_SERVICE_DESK_DRY_RUN_DELAY", default=0)

# allow running the deid-scripts in development
INSTALLED_APPS += ["commcare_connect.deid"]

# builds local data by driving the real app code; see commcare_connect/simulation/README.md
INSTALLED_APPS += ["commcare_connect.simulation"]

# keeps one migration leaf per app; its makemigrations replaces Django's. See "Migrations" in README.md
INSTALLED_APPS += ["django_linear_migrations"]

DATABASES["default"]["ENGINE"] = "django.contrib.gis.db.backends.postgis"  # noqa: F405

# Set the paths to the GDAL and GEOS libraries if we're on a Mac
if platform.system() == "Darwin":
    GDAL_LIBRARY_PATH = env("GDAL_LIBRARY_PATH")
    GEOS_LIBRARY_PATH = env("GEOS_LIBRARY_PATH")
