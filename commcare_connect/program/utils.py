from collections.abc import Collection, Iterable
from enum import IntEnum

from django.db.models import F, Q, QuerySet
from django.http import Http404

from commcare_connect.cache import quickcache
from commcare_connect.opportunity.models import Opportunity
from commcare_connect.organization.models import Organization, UserOrganizationMembership
from commcare_connect.program.models import Program
from commcare_connect.utils.db import get_object_by_uuid_or_int
from commcare_connect.utils.permission_const import ALL_ORG_ACCESS


class AccessLevel(IntEnum):
    """How much a request may do to a resource (program/opportunity/org).

    NONE: no access.
    VIEW: read-only (e.g. a program watcher).
    STANDARD: normal member access (e.g. a delivery org's day-to-day work on its own opportunity).
    ADMIN: full control, including changing the resource itself.
    """

    NONE = 0
    VIEW = 1
    STANDARD = 2
    ADMIN = 3

    @staticmethod
    def effective(level_a: "AccessLevel", level_b: "AccessLevel") -> "AccessLevel":
        """Return the weaker of two access levels."""
        return min(level_a, level_b)

    @property
    def has_view(self) -> bool:
        return self >= AccessLevel.VIEW

    @property
    def has_standard(self) -> bool:
        return self >= AccessLevel.STANDARD

    @property
    def has_admin(self) -> bool:
        return self >= AccessLevel.ADMIN


def user_access_for_org(membership) -> AccessLevel:
    """What the user's role within the org allows: admin -> ADMIN, member -> STANDARD, viewer -> VIEW."""
    if not membership:
        return AccessLevel.NONE
    if membership.is_admin:
        return AccessLevel.ADMIN
    if membership.is_member:
        return AccessLevel.STANDARD
    if membership.is_viewer:
        return AccessLevel.VIEW
    return AccessLevel.NONE


def org_access_for_program(org, program) -> AccessLevel:
    """What the org's relationship to the program allows: owner/funder -> ADMIN, watcher -> VIEW."""
    if not org or not program:
        return AccessLevel.NONE
    if org.id in (program.organization_id, program.funder_id):
        return AccessLevel.ADMIN
    # .all() so a prefetched watchers cache is used.
    if any(watcher.id == org.id for watcher in program.watchers.all()):
        return AccessLevel.VIEW
    return AccessLevel.NONE


def programs_administered_by(org_ids):
    """The programs these orgs administer: those they own or fund, the orgs `org_access_for_program` makes ADMIN."""
    return Program.objects.filter(Q(organization__in=org_ids) | Q(funder__in=org_ids))


def programs_accessible_to_org(org):
    if not org:
        return Program.objects.none()

    return programs_accessible_to_orgs([org])


def programs_accessible_to_orgs(orgs: Iterable[Organization]) -> QuerySet[Program]:
    """Programs that any of `orgs` runs, funds or watches. `org_access_for_program` says which of them."""
    org_ids = [org.id for org in orgs]
    watched = Program.objects.filter(id__in=Program.objects.filter(watchers__in=org_ids).values("id"))
    return programs_administered_by(org_ids) | watched


def _resource_access_level(request, resource, org_access_fn) -> AccessLevel:
    if not resource:
        return AccessLevel.NONE

    base_access = _base_access_level(request)
    if base_access is not None:
        return base_access

    org_level = org_access_fn(request.org, resource)
    user_level = user_access_for_org(request.org_membership)

    return AccessLevel.effective(org_level, user_level)


def program_access_level_from_request(request, program) -> AccessLevel:
    return _resource_access_level(request, program, org_access_for_program)


def opportunity_access_level_from_request(request, opportunity) -> AccessLevel:
    return _resource_access_level(request, opportunity, org_opportunity_access)


def org_opportunity_access(org, opportunity) -> AccessLevel:
    if not org or not opportunity:
        return AccessLevel.NONE
    if org.id in (opportunity.organization_id, opportunity.supervising_organization_id):
        return AccessLevel.ADMIN
    return org_access_for_program(org, opportunity.program)


def opportunities_accessible_to_org(org):
    if not org:
        return Opportunity.objects.none()
    return opportunities_accessible_to_orgs([org])


def opportunities_accessible_to_orgs(orgs: Collection[Organization]) -> QuerySet[Opportunity]:
    """Opportunities that any of `orgs` can see. `org_opportunity_access` says which of them can see each one."""
    org_ids = [org.id for org in orgs]
    return Opportunity.objects.filter(
        Q(organization__in=org_ids)
        | Q(supervising_organization__in=org_ids)
        | Q(program__in=programs_accessible_to_orgs(orgs))
    )


def orgs_ids_with_admin_access_to_opportunity(opportunity) -> set:
    """Every org with ADMIN access to this opportunity, independent of any request."""
    org_ids = {
        opportunity.organization_id,
        opportunity.supervising_organization_id,
        opportunity.program.organization_id,
    }
    if opportunity.program.funder_id:
        org_ids.add(opportunity.program.funder_id)
    return org_ids


def user_is_opportunity_admin(user, opportunity):
    """Admin of any org that has admin access to this opportunity."""
    if user.has_perm(ALL_ORG_ACCESS):
        return True
    return UserOrganizationMembership.objects.filter(
        user=user,
        organization_id__in=orgs_ids_with_admin_access_to_opportunity(opportunity),
        role=UserOrganizationMembership.Role.ADMIN,
    ).exists()


def user_is_managing_org_admin(user, opportunity):
    """Admin of an org that manages this opportunity: its supervising org, its program's org or its funder, but
    never the org running it, even when that org also holds one of those roles. ALL_ORG_ACCESS users always pass."""
    if user.has_perm(ALL_ORG_ACCESS):
        return True
    return UserOrganizationMembership.objects.filter(
        user=user,
        organization_id__in=orgs_ids_with_admin_access_to_opportunity(opportunity) - {opportunity.organization_id},
        role=UserOrganizationMembership.Role.ADMIN,
    ).exists()


def opportunities_where_user_is_managing_org_admin(user) -> QuerySet[Opportunity]:
    """The opportunities `user_is_managing_org_admin` is true for, without its ALL_ORG_ACCESS shortcut. Keep the two
    in step: the user is an admin of an org with admin access to the opportunity, other than the org running it."""
    admin_orgs = UserOrganizationMembership.objects.filter(
        user=user, role=UserOrganizationMembership.Role.ADMIN
    ).values("organization_id")
    managed = Q()
    for field in ("supervising_organization", "program__organization", "program__funder"):
        managed |= Q(**{f"{field}__in": admin_orgs}) & ~Q(**{field: F("organization")})
    return Opportunity.objects.filter(managed)


def opportunity_by_id(opp_id) -> Opportunity | None:
    queryset = Opportunity.objects.select_related("program", "organization")
    try:
        return get_object_by_uuid_or_int(queryset, str(opp_id), uuid_field="opportunity_id")
    except Http404:
        return None


def org_access_level_from_request(request) -> AccessLevel:
    """Access level for org-related operations depends on the user's role.
    Only the organization's users can access these operations.
    """
    base_access = _base_access_level(request)
    if base_access is not None:
        return base_access
    return user_access_for_org(request.org_membership)


def _base_access_level(request) -> AccessLevel | None:
    if not request.org:
        return AccessLevel.NONE
    if request.user.has_perm(ALL_ORG_ACCESS):
        return AccessLevel.ADMIN
    return None


@quickcache(vary_on=["opp_id"], timeout=60 * 60 * 24)
def get_cached_opp(opp_id) -> Opportunity | None:
    queryset = Opportunity.objects.select_related("program__organization")
    if str(opp_id).isdigit():
        return queryset.filter(pk=int(opp_id)).first()
    return queryset.filter(opportunity_id=opp_id).first()


def clear_cached_opp(opportunity) -> None:
    ids = (opportunity.pk, str(opportunity.pk), opportunity.opportunity_id, str(opportunity.opportunity_id))
    for opp_id in ids:
        get_cached_opp.clear(opp_id)


def is_opportunity_pm(request, opportunity) -> bool:
    return request.opp_access_level.has_admin and request.org.id != opportunity.organization_id


def populate_currency_and_country_fk_for_model(apps, model_name, app_label, total_label):
    """
    Migration util to populate currency_fk and country fields for a opportunity/program
    """
    Model = apps.get_model(app_label, model_name)
    Currency = apps.get_model("opportunity", "Currency")
    Country = apps.get_model("opportunity", "Country")

    # Build lookup dictionaries
    code_to_currency = {cur.code: cur for cur in Currency.objects.all()}
    currency_to_countries = {}
    for country in Country.objects.all():
        if country.currency_id:
            currency_to_countries.setdefault(country.currency_id, []).append(country)

    BATCH_SIZE = 100
    qs = Model.objects.exclude(currency__isnull=True).exclude(currency="").only("id", "currency").order_by("id")
    total = qs.count()
    print(f"Populating {total_label} currency_fk & country for {total} records...")

    for start in range(0, total, BATCH_SIZE):
        batch = list(qs[start : start + BATCH_SIZE])
        for record in batch:
            raw_code = (record.currency or "").strip().upper()
            if not raw_code:
                record.currency_fk = None
                record.country = None
                continue

            if raw_code not in code_to_currency:
                # Set to USD when code is incorrect
                currency_obj = code_to_currency["USD"]
                code_to_currency[currency_obj.code] = currency_obj
            else:
                currency_obj = code_to_currency[raw_code]

            record.currency_fk = currency_obj
            countries = currency_to_countries.get(currency_obj.code, [])
            record.country = countries[0] if len(countries) == 1 else None

        Model.objects.bulk_update(batch, ["currency_fk", "country"], batch_size=BATCH_SIZE)

    print(f"Finished populating {total_label} currency_fk and country fields.")
