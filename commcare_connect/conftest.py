import datetime
import importlib

import pytest
from django.apps import apps as django_apps
from django.contrib.auth.models import AnonymousUser, Permission
from django.contrib.messages.middleware import MessageMiddleware
from django.contrib.sessions.middleware import SessionMiddleware
from django.core.cache import cache
from rest_framework.test import APIClient, APIRequestFactory

from commcare_connect.commcarehq.tests.factories import HQServerFactory
from commcare_connect.opportunity.models import OpportunityClaimLimit
from commcare_connect.opportunity.tests.factories import (
    CommCareAppFactory,
    HQApiKeyFactory,
    OpportunityAccessFactory,
    OpportunityClaimFactory,
    OpportunityFactory,
    OpportunityVerificationFlagsFactory,
    PaymentUnitFactory,
)
from commcare_connect.organization.models import Organization
from commcare_connect.program.models import Program
from commcare_connect.program.tests.factories import ProgramFactory
from commcare_connect.users.models import User
from commcare_connect.users.tests.factories import (
    ConnectIdUserLinkFactory,
    MobileUserFactory,
    OrganizationFactory,
    OrgWithUsersFactory,
    ProgramManagerOrgWithUsersFactory,
    UserFactory,
)
from commcare_connect.utils.permission_const import ORG_MANAGEMENT_SETTINGS_ACCESS


@pytest.fixture(autouse=True)
def media_storage(settings, tmpdir):
    settings.MEDIA_ROOT = tmpdir.strpath


@pytest.fixture()
def api_rf() -> APIRequestFactory:
    """APIRequestFactory instance"""

    return APIRequestFactory()


@pytest.fixture
def api_client() -> APIClient:
    return APIClient()


@pytest.fixture
def organization(db) -> Organization:
    return OrgWithUsersFactory()


@pytest.fixture
def user(db) -> User:
    return UserFactory()


@pytest.fixture()
def opportunity(request, organization):
    hq_server = HQServerFactory()
    api_key = HQApiKeyFactory(hq_server=hq_server)
    learn_app = CommCareAppFactory(hq_server=hq_server)
    deliver_app = CommCareAppFactory(hq_server=hq_server)
    verification_flags = getattr(request, "param", {}).get("verification_flags", {})
    opp_options = {
        "is_test": False,
        "hq_server": hq_server,
        "api_key": api_key,
        "learn_app": learn_app,
        "deliver_app": deliver_app,
        "organization": organization,
    }
    opp_options.update(getattr(request, "param", {}).get("opp_options", {}))
    factory = OpportunityFactory(**opp_options)
    OpportunityVerificationFlagsFactory(opportunity=factory, **verification_flags)
    return factory


@pytest.fixture
def mobile_user(db, opportunity) -> User:
    user = MobileUserFactory()
    OpportunityAccessFactory(user=user, opportunity=opportunity)
    PaymentUnitFactory(opportunity=opportunity)
    return user


@pytest.fixture
def user_with_connectid_link(db, opportunity):
    user = MobileUserFactory()
    ConnectIdUserLinkFactory(
        user=user,
        commcare_username=f"test@{opportunity.learn_app.cc_domain}.commcarehq.org",
        hq_server=opportunity.hq_server,
    )
    if opportunity.learn_app.cc_domain != opportunity.deliver_app.cc_domain:
        ConnectIdUserLinkFactory(
            user=user, commcare_username=f"test@{opportunity.deliver_app.cc_domain}.commcarehq.org"
        )
    return user


@pytest.fixture
def paymentunit_options():
    # let tests parametrize as needed
    return {}


@pytest.fixture
def mobile_user_with_connect_link(db, opportunity, paymentunit_options) -> User:
    user = MobileUserFactory()
    access = OpportunityAccessFactory(user=user, opportunity=opportunity, accepted=True)
    claim = OpportunityClaimFactory(end_date=opportunity.end_date, opportunity_access=access)
    payment_units = PaymentUnitFactory.create_batch(
        2, opportunity=opportunity, parent_payment_unit=None, **(paymentunit_options)
    )
    budget_per_user = sum(p.max_total * p.budget_cost_per_delivery for p in payment_units)
    opportunity.total_budget = budget_per_user
    opportunity.save(update_fields=["total_budget"])
    OpportunityClaimLimit.create_claim_limits(opportunity, claim)
    ConnectIdUserLinkFactory(user=user, commcare_username=f"test@{opportunity.learn_app.cc_domain}.commcarehq.org")
    if opportunity.learn_app.cc_domain != opportunity.deliver_app.cc_domain:
        ConnectIdUserLinkFactory(
            user=user, commcare_username=f"test@{opportunity.deliver_app.cc_domain}.commcarehq.org"
        )
    return user


@pytest.fixture
def org_user_member(organization) -> User:
    return organization.memberships.filter(role="member").first().user


@pytest.fixture
def org_user_admin(organization) -> User:
    return organization.memberships.filter(role="admin").first().user


@pytest.fixture
def user_with_directory_access(db) -> User:
    user = UserFactory()
    user.user_permissions.add(Permission.objects.get(codename="llo_directory_management_access"))
    return user


@pytest.fixture
def program_manager_org(db) -> Organization:
    return ProgramManagerOrgWithUsersFactory()


@pytest.fixture(params=["ended", "no_end_date"])
def unusable_end_date(request):
    if request.param == "ended":
        return datetime.date.today() - datetime.timedelta(days=1)
    return None


@pytest.fixture
def pm_opportunity(organization, program_manager_org):
    program = ProgramFactory(organization=program_manager_org)
    return OpportunityFactory(program=program, organization=organization)


@pytest.fixture
def program_manager_org_user_member(program_manager_org) -> User:
    return program_manager_org.memberships.filter(role="member").first().user


@pytest.fixture
def program_manager_org_user_admin(program_manager_org) -> User:
    return program_manager_org.memberships.filter(role="admin").first().user


@pytest.fixture
def program(program_manager_org) -> Program:
    return ProgramFactory(organization=program_manager_org)


@pytest.fixture
def funder_org(db) -> Organization:
    return OrganizationFactory(funder=True)


@pytest.fixture
def watcher_org(db) -> Organization:
    return OrganizationFactory()


@pytest.fixture
def supervisor_org(db) -> Organization:
    return OrganizationFactory()


@pytest.fixture
def opp_orgs(pm_opportunity, supervisor_org, funder_org, watcher_org):
    """Every org with a distinct relationship to `pm_opportunity`."""
    program = pm_opportunity.program
    program.funder = funder_org
    program.save()
    program.watchers.add(watcher_org)
    pm_opportunity.supervising_organization = supervisor_org
    pm_opportunity.save()
    return {
        "delivery": pm_opportunity.organization,
        "supervisor": supervisor_org,
        "program_org": program.organization,
        "funder": funder_org,
        "watcher": watcher_org,
        "unrelated": OrganizationFactory(),
    }


@pytest.fixture(autouse=True)
def ensure_currency_country_data(db):
    # These models get flushed in between tests; so make sure they exist
    Currency = django_apps.get_model("opportunity", "Currency")
    if Currency.objects.exists():
        return
    migration_module = importlib.import_module(
        "commcare_connect.opportunity.migrations.0092_currency_country_opportunity_currency_fk"
    )
    migration_module.load_currency_and_country_data(django_apps, schema_editor=None)


@pytest.fixture(autouse=True)
def ensure_default_billed_entity(db):
    # transaction=True tests flush the row migration 0160 seeds, and invoices can't be created without a default.
    # Same text as the seed, so the PDF still matches the old hardcoded address after a flush.
    BilledEntity = django_apps.get_model("opportunity", "BilledEntity")
    BilledEntity.objects.get_or_create(
        is_default=True,
        defaults={
            "name": "Dimagi, Inc.",
            "address": "245 Main Street, 2nd Floor\nCambridge, MA 02142, USA\n+1 617.649.2214",
        },
    )


@pytest.fixture
def anonymous_request(rf):
    """Builds a RequestFactory request with the user, session and messages that templates and allauth expect."""

    def make(method="get", path="/", data=None, **extra):
        request = getattr(rf, method)(path, data or {}, **extra)
        request.user = AnonymousUser()
        SessionMiddleware(lambda r: None).process_request(request)
        MessageMiddleware(lambda r: None).process_request(request)
        return request

    return make


@pytest.fixture
def settings_admin(user):
    app_label, codename = ORG_MANAGEMENT_SETTINGS_ACCESS.split(".")
    user.user_permissions.add(
        user.user_permissions.model.objects.get(content_type__app_label=app_label, codename=codename)
    )
    return user


@pytest.fixture
def hq_grants_app_access(monkeypatch):
    """HQ lets every key fetch every app and create mobile workers everywhere, for tests of the opportunity forms
    and the managed opportunity API that aren't about the key check."""
    for module in ("commcare_connect.opportunity.forms", "commcare_connect.program.api.serializers"):
        monkeypatch.setattr(f"{module}.check_api_key_access", lambda api_key, paths: [None for _path in paths])


@pytest.fixture
def clear_flag_cache():
    # Waffle caches flags in Redis and invalidates on commit, which never happens in a test, so a flag from an
    # earlier test can be served from the cache.
    cache.clear()
