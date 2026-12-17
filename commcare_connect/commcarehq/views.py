import datetime
import json
import logging
import uuid

from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import HttpResponse
from django.template.loader import render_to_string
from django.utils.translation import gettext_lazy as _
from django.views.decorators.http import require_GET

from commcare_connect.commcarehq.const import (
    APP_DOMAIN_PLACEHOLDER_CHOICE,
    APP_PLACEHOLDER_CHOICE,
    DOMAIN_PLACEHOLDER_CHOICE,
)
from commcare_connect.opportunity.models import HQApiKey, Opportunity
from commcare_connect.utils.commcarehq_api import (
    CommCareHQAccessDenied,
    CommCareHQAPIException,
    get_applications_for_user_by_domain,
    get_domains_for_user,
    is_valid_hq_domain_name,
)

logger = logging.getLogger(__name__)


class OptionsUnavailable(Exception):
    """A setup select has nothing to offer. `message` says why, and what to do about it."""

    def __init__(self, message):
        super().__init__(message)
        self.message = message


# used for loading domain dropdown
@require_GET
@login_required
def get_domains(request):
    hq_server = request.GET.get("hq_server")
    api_key_id = request.GET.get("api_key")
    if not hq_server or not api_key_id:
        return render_options([DOMAIN_PLACEHOLDER_CHOICE])
    try:
        options = domain_options(get_users_api_key(request, hq_server, api_key_id))
    except OptionsUnavailable as e:
        options = [("", e.message)]
    return render_options(options)


# used for loading learn_app and deliver_app dropdowns
@require_GET
@login_required
def get_application(request):
    hq_server = request.GET.get("hq_server")
    api_key_id = request.GET.get("api_key")
    domain = request.GET.get("learn_app_domain") or request.GET.get("deliver_app_domain")
    if not hq_server or not api_key_id or not domain:
        return render_options([APP_DOMAIN_PLACEHOLDER_CHOICE])
    try:
        options = application_options(
            get_users_api_key(request, hq_server, api_key_id),
            domain,
            editing_opportunity_id=parse_uuid(request.GET.get("opportunity")),
        )
    except OptionsUnavailable as e:
        options = [("", e.message)]
    return render_options(options)


def parse_uuid(value):
    """Return `value` as a UUID, or None when it is missing or isn't one.

    The Edit page sends its opportunity's UUID so its own apps stay on offer. A missing or malformed one only
    means no opportunity is being edited, so the selects still load."""
    try:
        return uuid.UUID(value)
    except (TypeError, ValueError, AttributeError):
        return None


def render_options(options):
    """Render `(value, label)` pairs as `<option>` tags.

    Always answers 200, even with a message about why there are no options, because htmx doesn't swap in an error
    response and the select would keep its old text."""
    return HttpResponse(render_to_string("commcarehq/select_options.html", {"options": options}))


def get_users_api_key(request, hq_server, api_key_id):
    """Return the user's own API key with this ID.

    The Edit page can show the opportunity's current key though a colleague added it. The selects only ever use
    the user's own keys, so for any other key (or an ID that isn't a number) they say what to do instead."""
    try:
        api_key = (
            HQApiKey.objects.filter(id=api_key_id, hq_server=hq_server, user=request.user)
            .select_related("hq_server", "user")
            .first()
        )
    except (TypeError, ValueError):
        api_key = None
    if api_key is None:
        raise OptionsUnavailable(_("Select one of your own API keys to load project spaces and apps."))
    return api_key


def domain_options(api_key):
    """Return the `(value, label)` options for the domain select."""
    try:
        domains = get_domains_for_user(api_key)
    except CommCareHQAPIException as e:
        raise _hq_error_unavailable(
            e,
            denied_message=_(
                "CommCare HQ refused this API key. Check that it is still active, or select another key."
            ),
            failed_message=_("Couldn't load domains from CommCare HQ. Try again."),
        ) from e
    if not domains:
        raise OptionsUnavailable(_("No project spaces found for this API key."))
    return [("", _("Select a Domain.")), *((domain, domain) for domain in domains)]


def application_options(api_key, domain, editing_opportunity_id=None):
    """Return the `(value, label)` options for an app select, leaving out apps that active opportunities already
    use. The opportunity being edited (`editing_opportunity_id`, a UUID or None) doesn't count, so its own apps stay on
    offer when the selects reload."""
    # The domain goes into the HQ URL path, so text like "../" must never reach HQ.
    if not is_valid_hq_domain_name(domain):
        raise OptionsUnavailable(_("This isn't a valid project space name. Select another domain."))
    try:
        applications = get_applications_for_user_by_domain(api_key, domain)
    except CommCareHQAPIException as e:
        raise _hq_error_unavailable(
            e,
            # The same key has just listed this domain, so a refusal here is about access to the domain's apps.
            denied_message=_(
                "CommCare HQ refused access to this project space's apps. Check that the API key's user can "
                "see its applications, or select another domain."
            ),
            failed_message=_("Couldn't load apps from CommCare HQ. Try again."),
        ) from e
    if not applications:
        raise OptionsUnavailable(_("No apps found in this project space."))

    used_app_ids = _app_ids_used_by_active_opportunities(domain, exclude_opportunity_id=editing_opportunity_id)
    available = [(json.dumps(app), app["name"]) for app in applications if app["id"] not in used_app_ids]
    if not available:
        raise OptionsUnavailable(_("All apps in this project space are already used by active opportunities."))
    return [APP_PLACEHOLDER_CHOICE, *available]


def _app_ids_used_by_active_opportunities(domain, exclude_opportunity_id=None):
    active_opps = Opportunity.objects.filter(
        Q(learn_app__cc_domain=domain) | Q(deliver_app__cc_domain=domain),
        active=True,
        end_date__gte=datetime.date.today(),
    )
    if exclude_opportunity_id is not None:
        active_opps = active_opps.exclude(opportunity_id=exclude_opportunity_id)
    active_opp_apps = active_opps.values_list(
        "learn_app__cc_domain", "learn_app__cc_app_id", "deliver_app__cc_domain", "deliver_app__cc_app_id"
    )
    used_app_ids = set()
    for learn_domain, learn_app_id, deliver_domain, deliver_app_id in active_opp_apps:
        if learn_domain == domain:
            used_app_ids.add(learn_app_id)
        if deliver_domain == domain:
            used_app_ids.add(deliver_app_id)
    return used_app_ids


def _hq_error_unavailable(error, *, denied_message, failed_message):
    """The OptionsUnavailable to raise for an HQ error, logged at a level that matches whose problem it is."""
    # A refused key is the user's to fix, so it's only a warning; anything else means HQ is failing us.
    if isinstance(error, CommCareHQAccessDenied):
        logger.warning("CommCare HQ refused a setup select request: %s", error)
        return OptionsUnavailable(denied_message)
    logger.error("CommCare HQ request for a setup select failed: %s", error)
    return OptionsUnavailable(failed_message)
