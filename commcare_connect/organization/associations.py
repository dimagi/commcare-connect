"""The programs and opportunities an organization takes part in, and its roles in them."""

from collections.abc import Callable
from dataclasses import dataclass, field

from django.db.models import Q
from django.urls import reverse
from django.utils.translation import gettext

from commcare_connect.opportunity.models import Opportunity
from commcare_connect.organization.models import UserOrganizationMembership
from commcare_connect.program.models import Program, ProgramApplication
from commcare_connect.program.utils import (
    AccessLevel,
    org_access_for_program,
    org_opportunity_access,
    user_access_for_org,
)
from commcare_connect.utils.permission_const import ALL_ORG_ACCESS


@dataclass
class Association:
    name: str
    roles: list[str] = field(default_factory=list)
    status: str | None = None
    # The page in Connect for the viewer to open, or None when they can't open it.
    url: str | None = None


def program_associations(organization, viewer):
    """The programs ``organization`` manages, funds, applied to or was invited to, or watches, newest first.

    An application's status is the association's status, whatever it is.
    """
    applications = {
        application.program_id: application
        for application in ProgramApplication.objects.filter(organization=organization)
    }
    programs = (
        Program.objects.filter(
            Q(organization=organization)
            | Q(funder=organization)
            | Q(watchers=organization)
            | Q(id__in=applications.keys())
        )
        .distinct()
        .select_related("organization")
        .prefetch_related("watchers")
        .order_by("-date_created", "-id")
    )
    linker = _Linker(viewer)
    cards = _ProgramCards(linker.organizations)
    associations = []
    for program in programs:
        application = applications.get(program.id)
        associations.append(
            Association(
                name=program.name,
                roles=_program_roles(organization, program, application),
                status=application.get_status_display() if application else None,
                url=linker.link(
                    owner=program.organization,
                    can_open=lambda membership, program=program: cards.shows(membership.organization, program),
                    url_for=lambda org, program=program: _program_card_url(org, program),
                ),
            )
        )
    return associations


def opportunity_associations(organization, viewer):
    """The opportunities ``organization`` runs or supervises, newest first, with whether each runs."""
    opportunities = (
        Opportunity.objects.filter(Q(organization=organization) | Q(supervising_organization=organization))
        .select_related("organization", "program")
        .prefetch_related("program__watchers")
        .order_by("-date_created", "-id")
    )
    linker = _Linker(viewer)
    return [
        Association(
            name=opportunity.name,
            roles=_opportunity_roles(organization, opportunity),
            status=_opportunity_status(opportunity),
            url=linker.link(
                owner=opportunity.organization,
                can_open=lambda membership, opportunity=opportunity: _can_view_opportunity(membership, opportunity),
                url_for=lambda org, opportunity=opportunity: reverse(
                    "opportunity:detail", args=(org.slug, opportunity.opportunity_id)
                ),
            ),
        )
        for opportunity in opportunities
    ]


def _program_roles(organization, program, application):
    roles = []
    if program.organization_id == organization.id:
        roles.append(gettext("Program Manager"))
    if program.funder_id == organization.id:
        roles.append(gettext("Funder"))
    if application:
        roles.append(gettext("Implementer"))
    if any(watcher.id == organization.id for watcher in program.watchers.all()):
        roles.append(gettext("Watcher"))
    return roles


def _opportunity_roles(organization, opportunity):
    roles = []
    if opportunity.organization_id == organization.id:
        roles.append(gettext("Implementer"))
    if opportunity.supervising_organization_id == organization.id:
        roles.append(gettext("Supervising organization"))
    return roles


def _opportunity_status(opportunity):
    if opportunity.is_active:
        return gettext("Active")
    if opportunity.has_ended:
        return gettext("Ended")
    return gettext("Inactive")


class _Linker:
    """Links a program or opportunity through an organization of the viewer whose page can open it.

    Viewers with access to every organization open it through the organization that owns it.
    """

    def __init__(self, viewer):
        self.all_access = viewer.has_perm(ALL_ORG_ACCESS)
        self.memberships = list(UserOrganizationMembership.objects.filter(user=viewer).select_related("organization"))

    @property
    def organizations(self):
        return [membership.organization for membership in self.memberships]

    def link(self, *, owner, can_open: Callable, url_for: Callable):
        if self.all_access:
            return url_for(owner)
        for membership in self.memberships:
            if can_open(membership):
                return url_for(membership.organization)
        return None


class _ProgramCards:
    """Which programs an organization's program page shows a card for.

    Program managers, funders and watchers get the program manager page, with the programs they run, fund or
    watch. Other organizations get the network manager page, with the programs they have an application to.
    """

    def __init__(self, organizations):
        self.program_manager_pages = {org.id for org in organizations if _has_program_manager_page(org)}
        self.applications = set(
            ProgramApplication.objects.filter(organization__in=organizations).values_list(
                "organization_id", "program_id"
            )
        )

    def shows(self, organization, program):
        if organization.id in self.program_manager_pages:
            return org_access_for_program(organization, program) >= AccessLevel.VIEW
        return (organization.id, program.id) in self.applications


def _has_program_manager_page(organization):
    return organization.program_manager or organization.funder or organization.watched_programs.exists()


def _program_card_url(organization, program):
    return f"{reverse('program:home', args=(organization.slug,))}#program-{program.slug}"


def _can_view_opportunity(membership, opportunity):
    org_level = org_opportunity_access(membership.organization, opportunity)
    return AccessLevel.effective(org_level, user_access_for_org(membership)) >= AccessLevel.VIEW
