from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path, re_path
from django.views import defaults as default_views
from django.views.generic import TemplateView
from django.views.i18n import JavaScriptCatalog
from drf_spectacular.views import SpectacularAPIView, SpectacularSwaggerView
from rest_framework.authtoken.views import obtain_auth_token

from commcare_connect.health import views as health_views
from commcare_connect.organization.urls import directory_urlpatterns
from commcare_connect.organization.views import context_selector_tree, no_organization, organization_create
from commcare_connect.solicitation.urls import (
    marketplace_urlpatterns,
    my_application_urlpatterns,
    received_application_urlpatterns,
    review_urlpatterns,
)

from . import views

urlpatterns = [
    path("", include("commcare_connect.prelogin.urls")),
    path("about/", TemplateView.as_view(template_name="pages/about.html"), name="about"),
    # Marketing robots.txt + sitemap.xml. Exported (verbatim) from
    # dimagi-internal/connect-prelogin into templates/prelogin/ by
    # tools/export-to-django.py; they must be served from the SITE ROOT
    # (connect.dimagi.com/robots.txt, /sitemap.xml), so a TemplateView at root
    # — not the static/prelogin copy — is what satisfies them. Keep sitemap.xml's
    # URL list in sync with the prelogin marketing routes.
    path(
        "robots.txt",
        TemplateView.as_view(template_name="prelogin/robots.txt", content_type="text/plain"),
        name="robots_txt",
    ),
    path(
        "sitemap.xml",
        TemplateView.as_view(template_name="prelogin/sitemap.xml", content_type="application/xml"),
        name="sitemap_xml",
    ),
    path(".well-known/assetlinks.json", views.assetlinks_json, name="assetlinks_json"),
    # Health checks: see commcare_connect/health/README.md
    re_path(r"^up/?$", health_views.up, name="up"),
    re_path(r"^export/up/?$", health_views.up, name="export_up"),
    path("status/", health_views.HealthCheck.as_view(), name="health_check"),
    path("status/<slug:subset>/", health_views.HealthCheck.as_view(), name="health_check_subset"),
    # Django Admin, use {% url 'admin:index' %}
    path(settings.ADMIN_URL, admin.site.urls),
    path("o/", include("oauth2_provider.urls", namespace="oauth2_provider")),
    # User management
    path("users/", include("commcare_connect.users.urls", namespace="users")),
    path("accounts/", include("allauth.urls")),
    # Your stuff: custom urls includes go here
    path("register/organization/", organization_create, name="organization_create"),
    path("no-organization/", no_organization, name="no_organization"),
    path("context-selector-tree/", context_selector_tree, name="context_selector_tree"),
    path("organizations/", include((directory_urlpatterns, "organization_directory"))),
    path("solicitations/", include((marketplace_urlpatterns, "marketplace"))),
    path("a/<slug:org_slug>/", include("commcare_connect.organization.urls")),
    path("a/<slug:org_slug>/opportunity/", include("commcare_connect.opportunity.urls", namespace="opportunity")),
    path("a/<slug:org_slug>/program/", include("commcare_connect.program.urls", namespace="program")),
    path("a/<slug:org_slug>/solicitations/reviews/", include((review_urlpatterns, "solicitation_reviews"))),
    path("a/<slug:org_slug>/solicitations/", include("commcare_connect.solicitation.urls", namespace="solicitation")),
    path("a/<slug:org_slug>/applications/", include((received_application_urlpatterns, "received_applications"))),
    path("a/<slug:org_slug>/my-applications/", include((my_application_urlpatterns, "my_applications"))),
    path(
        "a/<slug:org_slug>/microplanning/", include("commcare_connect.microplanning.urls", namespace="microplanning")
    ),
    path("flags/", include("commcare_connect.flags.urls", namespace="flags")),
    path("admin_reports/", include("commcare_connect.reports.urls")),
    path("hq/", include("commcare_connect.commcarehq.urls", namespace="commcarehq")),
    path("export/", include("commcare_connect.data_export.urls", namespace="data_export")),
    # Translations for strings in static JS files: gettext(), interpolate() etc.
    path("jsi18n/", JavaScriptCatalog.as_view(), name="javascript-catalog"),
] + static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

# API URLS
urlpatterns += [
    # API base url
    path("api/", include("config.api_router")),
    # DRF auth token
    path("auth-token/", obtain_auth_token),
    path("api/schema/", SpectacularAPIView.as_view(), name="api-schema"),
    path(
        "api/docs/",
        SpectacularSwaggerView.as_view(url_name="api-schema"),
        name="api-docs",
    ),
]

if settings.DEBUG:
    # This allows the error pages to be debugged during development, just visit
    # these url in browser to see how these error pages look like.
    urlpatterns += [
        path(
            "400/",
            default_views.bad_request,
            kwargs={"exception": Exception("Bad Request!")},
        ),
        path(
            "403/",
            default_views.permission_denied,
            kwargs={"exception": Exception("Permission Denied")},
        ),
        path(
            "404/",
            default_views.page_not_found,
            kwargs={"exception": Exception("Page not Found")},
        ),
        path("500/", default_views.server_error),
    ]
    if "debug_toolbar" in settings.INSTALLED_APPS:
        import debug_toolbar

        urlpatterns = [path("__debug__/", include(debug_toolbar.urls))] + urlpatterns
