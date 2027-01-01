from datetime import timedelta
from unittest import mock

import pytest
from django.core.cache import cache
from django.db import IntegrityError
from django.test import TestCase
from django.utils import timezone
from waffle.utils import get_cache, get_setting, keyfmt

from commcare_connect.commcarehq.tests.factories import HQServerFactory
from commcare_connect.flags.tests.factories import FlagFactory
from commcare_connect.opportunity.models import CommCareApp, LabsRecord
from commcare_connect.opportunity.tests.factories import CommCareAppFactory, OpportunityFactory, PaymentFactory
from commcare_connect.organization.merge import (
    HANDLED_RELATIONS,
    SIMPLE_REASSIGNMENTS,
    SKIPPED_RELATIONS,
    MergeNotAllowed,
    _move_program_watchers,
    merge_organizations,
    relation_counts,
)
from commcare_connect.organization.models import (
    Contact,
    Organization,
    OrganizationInvite,
    OrganizationMerge,
    UserOrganizationMembership,
)
from commcare_connect.program.models import ProgramApplication, ProgramApplicationStatus
from commcare_connect.program.tests.factories import ProgramApplicationFactory, ProgramFactory
from commcare_connect.program.utils import get_cached_opp
from commcare_connect.solicitation.models import SolicitationApplication, SolicitationInvitation
from commcare_connect.solicitation.tests.factories import (
    SolicitationApplicationFactory,
    SolicitationFactory,
    SolicitationInvitationFactory,
)
from commcare_connect.users.tests.factories import (
    ContactFactory,
    MembershipFactory,
    OrganizationFactory,
    OrganizationInviteFactory,
    UserFactory,
)

pytestmark = pytest.mark.django_db

Status = ProgramApplicationStatus


@pytest.fixture
def source():
    return OrganizationFactory(name="Source Organization")


@pytest.fixture
def target():
    return OrganizationFactory(name="Target Organization")


@pytest.fixture
def funder_target():
    """A target allowed to inherit the source's ``Program.funder`` rows."""
    return OrganizationFactory(name="Target Organization", funder=True)


@pytest.fixture
def failing_merge():
    """Break the merge at its last step, once every earlier step has already run."""
    with mock.patch(
        "commcare_connect.organization.merge._clear_flag_memberships",
        side_effect=RuntimeError("boom"),
    ):
        yield


class TestMergeRecord:
    def test_merge_is_recorded(self, source, target, user):
        source_id, source_slug, source_name = source.id, source.slug, source.name

        merge_organizations(source, target, merged_by=user)

        record = OrganizationMerge.objects.get()
        assert (record.source_id, record.source_slug, record.source_name) == (source_id, source_slug, source_name)
        assert (record.target_id, record.target_slug) == (target.id, target.slug)
        assert record.merged_by == user
        assert record.merged_at is not None

    def test_merge_chain_keeps_each_target(self, source, target):
        final_target = OrganizationFactory(name="Final Organization")
        target_id, target_slug = target.id, target.slug

        merge_organizations(source, target, merged_by=UserFactory())
        merge_organizations(target, final_target, merged_by=UserFactory())

        first_merge = OrganizationMerge.objects.order_by("id").first()
        assert (first_merge.target_id, first_merge.target_slug) == (target_id, target_slug)

    def test_a_second_merge_of_the_same_source_is_refused(self, source, target):
        # Two admins confirming the same merge at once: the second still holds the source from before the first.
        stale_source = Organization.objects.get(pk=source.pk)
        merge_organizations(source, target, merged_by=UserFactory())

        with pytest.raises(IntegrityError):
            merge_organizations(stale_source, OrganizationFactory(), merged_by=UserFactory())

        assert OrganizationMerge.objects.count() == 1

    def test_refused_merge_records_nothing(self, source):
        with pytest.raises(MergeNotAllowed):
            merge_organizations(source, source, merged_by=UserFactory())

        assert not OrganizationMerge.objects.exists()


class TestMergeGuards:
    def test_self_merge_is_refused(self, source):
        with pytest.raises(MergeNotAllowed):
            merge_organizations(source, source, merged_by=UserFactory())

        assert Organization.objects.filter(pk=source.pk).exists()

    def test_unsaved_organization_is_refused(self, target):
        with pytest.raises(MergeNotAllowed):
            merge_organizations(Organization(name="Never Saved"), target, merged_by=UserFactory())

    @pytest.mark.parametrize("with_hq_server", [True, False], ids=["hq_server", "no_hq_server"])
    def test_a_commcare_app_both_organizations_hold_is_refused(self, source, target, with_hq_server):
        """Merging would break the survivor's next get_or_create on that app. ``hq_server`` is nullable."""
        shared = dict(
            cc_app_id="shared-app",
            cc_domain="shared-domain",
            hq_server=HQServerFactory() if with_hq_server else None,
        )
        CommCareAppFactory(organization=source, **shared)
        CommCareAppFactory(organization=target, **shared)

        with pytest.raises(MergeNotAllowed, match="shared-domain/shared-app"):
            merge_organizations(source, target, merged_by=UserFactory())

        assert Organization.objects.filter(pk=source.pk).exists()

    def test_a_source_funding_a_program_is_refused_when_the_target_is_not_a_funder(self, source, target):
        """Funder status is not carried over, so the operator has to grant it deliberately."""
        ProgramFactory(funder=source, name="Zinc Supplementation")

        with pytest.raises(MergeNotAllowed, match="Zinc Supplementation"):
            merge_organizations(source, target, merged_by=UserFactory())

        assert Organization.objects.filter(pk=source.pk).exists()

    def test_a_funder_target_inherits_the_funded_programs(self, source):
        target = OrganizationFactory(name="Target Organization", funder=True)
        program = ProgramFactory(funder=source, name="Zinc Supplementation")

        merge_organizations(source, target, merged_by=UserFactory())

        program.refresh_from_db()
        assert program.funder == target

    def test_a_source_marked_as_a_funder_but_funding_nothing_is_allowed(self, target):
        source = OrganizationFactory(name="Source Organization", funder=True)

        merge_organizations(source, target, merged_by=UserFactory())

        target.refresh_from_db()
        assert target.funder is False

    def test_a_program_manager_target_inherits_the_owned_programs(self):
        source = OrganizationFactory(name="Source Organization", program_manager=True)
        target = OrganizationFactory(name="Target Organization", program_manager=True)
        program = ProgramFactory(organization=source, name="Zinc Supplementation")

        merge_organizations(source, target, merged_by=UserFactory())

        program.refresh_from_db()
        assert program.organization == target

    def test_a_program_manager_source_is_refused_when_the_target_is_not_one(self, target):
        """The operator has to decide whether the role is carried over or retired with the source."""
        source = OrganizationFactory(name="Source Organization", program_manager=True)

        with pytest.raises(MergeNotAllowed, match="marked as a program manager"):
            merge_organizations(source, target, merged_by=UserFactory())

        assert Organization.objects.filter(pk=source.pk).exists()

    @pytest.mark.parametrize("differing_field", ["cc_app_id", "cc_domain", "hq_server"])
    def test_apps_differing_in_any_key_field_are_allowed(self, source, target, differing_field):
        shared = dict(cc_app_id="an-app", cc_domain="a-domain", hq_server=HQServerFactory())
        CommCareAppFactory(organization=source, **shared)
        other = {"cc_app_id": "other-app", "cc_domain": "other-domain", "hq_server": HQServerFactory()}
        CommCareAppFactory(organization=target, **{**shared, differing_field: other[differing_field]})

        merge_organizations(source, target, merged_by=UserFactory())

        assert CommCareApp.objects.filter(organization=target).count() == 2


class TestSourceRemoval:
    def test_source_is_deleted_and_target_survives(self, source, target):
        summary = merge_organizations(source, target, merged_by=UserFactory())

        assert not Organization.objects.filter(pk=source.pk).exists()
        assert Organization.objects.filter(pk=target.pk).exists()
        assert summary.source_slug == source.slug
        assert summary.target_slug == target.slug


class TestProfileFields:
    """The target keeps its own profile; the source's is discarded."""

    @pytest.mark.parametrize(
        ("capability", "source_value", "target_value"),
        [
            ("program_manager", False, False),
            ("program_manager", False, True),
            # ("program_manager", True, False) is refused outright; see TestMergeGuards.
            ("program_manager", True, True),
            ("funder", False, False),
            ("funder", False, True),
            ("funder", True, False),
            ("funder", True, True),
        ],
    )
    def test_capability_flag_keeps_the_target_value(self, capability, source_value, target_value):
        source = OrganizationFactory(**{capability: source_value})
        target = OrganizationFactory(**{capability: target_value})

        merge_organizations(source, target, merged_by=UserFactory())

        target.refresh_from_db()
        assert getattr(target, capability) is target_value

    def test_no_profile_field_is_taken_from_the_source(self):
        """A sweep, so a profile field added to Organization later is covered without touching this test."""
        source = OrganizationFactory(name="Source Organization", program_manager=True, funder=True)
        target = OrganizationFactory(name="Target Organization", program_manager=True, funder=True)
        before = _profile_snapshot(target)

        merge_organizations(source, target, merged_by=UserFactory())

        target.refresh_from_db()
        assert _profile_snapshot(target) == before


def _profile_snapshot(organization: Organization) -> dict:
    return {field.attname: getattr(organization, field.attname) for field in organization._meta.concrete_fields}


class TestSimpleReassignments:
    def test_every_plain_foreign_key_is_repointed(self, source, funder_target):
        commcare_app = CommCareAppFactory(organization=source)
        opportunity = OpportunityFactory(organization=source)
        supervised = OpportunityFactory(supervising_organization=source)
        payment = PaymentFactory(organization=source)
        labs_record = LabsRecord.objects.create(experiment="merge-test", type="note", data={}, organization=source)
        contact = ContactFactory(organization=source)
        owned_program = ProgramFactory(organization=source)
        funded_program = ProgramFactory(funder=source)
        solicitation = SolicitationFactory(organization=source)
        application = SolicitationApplicationFactory(organization=source)

        merge_organizations(source, funder_target, merged_by=UserFactory())

        for obj, field_name in [
            (commcare_app, "organization"),
            (opportunity, "organization"),
            (supervised, "supervising_organization"),
            (payment, "organization"),
            (labs_record, "organization"),
            (contact, "organization"),
            (owned_program, "organization"),
            (funded_program, "funder"),
            (solicitation, "organization"),
            (application, "organization"),
        ]:
            obj.refresh_from_db()
            assert getattr(obj, field_name) == funder_target, f"{type(obj).__name__}.{field_name} was not reassigned"

    def test_summary_reports_a_count_for_every_listed_relation(self, source, target):
        ProgramFactory(organization=source)

        summary = merge_organizations(source, target, merged_by=UserFactory())

        assert set(summary.reassigned) == {relation.label for relation in SIMPLE_REASSIGNMENTS}
        assert summary.reassigned["program.Program.organization"] == 1
        assert summary.reassigned["opportunity.Payment.organization"] == 0


class TestContacts:
    @pytest.mark.parametrize("target_has_main", [True, False])
    def test_target_keeps_at_most_one_main_contact(self, source, target, target_has_main):
        source_main = ContactFactory(organization=source, is_main_poc=True)
        target_main = ContactFactory(organization=target, is_main_poc=target_has_main)

        merge_organizations(source, target, merged_by=UserFactory())

        source_main.refresh_from_db()
        assert source_main.organization == target
        assert source_main.is_main_poc != target_has_main
        assert target.contacts.filter(is_main_poc=True).get() == (target_main if target_has_main else source_main)

    def test_merged_contacts_are_marked_as_changed(self, source, target):
        source_main = ContactFactory(organization=source, is_main_poc=True)
        other_source_contact = ContactFactory(organization=source)
        ContactFactory(organization=target, is_main_poc=True)
        an_hour_ago = timezone.now() - timedelta(hours=1)
        Contact.objects.filter(organization=source).update(date_modified=an_hour_ago)

        merge_organizations(source, target, merged_by=UserFactory())

        for contact in (source_main, other_source_contact):
            contact.refresh_from_db()
            assert contact.date_modified > an_hour_ago


class TestProgramWatchers:
    def test_watched_programs_move_to_the_target(self, source, target):
        program = ProgramFactory()
        program.watchers.add(source)

        summary = merge_organizations(source, target, merged_by=UserFactory())

        assert list(program.watchers.all()) == [target]
        assert summary.watchers_moved == 1

    def test_no_duplicate_when_both_organizations_watch(self, source, target):
        program = ProgramFactory()
        program.watchers.add(source, target)

        moved = _move_program_watchers(source, target)

        assert moved == 1
        # Asserted without merge_organizations, so the source's removal is
        # attributable to the helper rather than to source.delete()'s cascade.
        assert list(program.watchers.all()) == [target]


class TestProgramApplications:
    def test_source_only_application_moves(self, source, target):
        application = ProgramApplicationFactory(organization=source)

        summary = merge_organizations(source, target, merged_by=UserFactory())

        application.refresh_from_db()
        assert application.organization == target
        assert summary.program_applications_moved == 1
        assert summary.program_applications_deduped == 0

    @pytest.mark.parametrize("status", [Status.INVITED, Status.APPLIED, Status.ACCEPTED])
    def test_matching_application_to_the_same_program_is_deduped(self, source, target, status):
        program = ProgramFactory()
        source_application = ProgramApplicationFactory(program=program, organization=source, status=status)
        ProgramApplicationFactory(program=program, organization=target, status=status)

        summary = merge_organizations(source, target, merged_by=UserFactory())

        applications = ProgramApplication.objects.filter(program=program)
        assert applications.count() == 1, "moving both would violate unique_program_application_per_organization"
        surviving = applications.get()
        assert surviving.organization == target
        assert surviving.status == status
        assert not ProgramApplication.objects.filter(pk=source_application.pk).exists()
        assert summary.program_applications_deduped == 1

    @pytest.mark.parametrize(
        ("source_status", "target_status"),
        [
            (Status.ACCEPTED, Status.REJECTED),
            (Status.INVITED, Status.ACCEPTED),
            (Status.INVITED, Status.APPLIED),
            (Status.DECLINED, Status.REJECTED),
        ],
    )
    def test_conflicting_status_for_the_same_program_is_rejected(self, source, target, source_status, target_status):
        program = ProgramFactory(name="Nutrition Pilot")
        ProgramApplicationFactory(program=program, organization=source, status=source_status)
        ProgramApplicationFactory(program=program, organization=target, status=target_status)

        with pytest.raises(MergeNotAllowed, match="Nutrition Pilot"):
            merge_organizations(source, target, merged_by=UserFactory())

        assert ProgramApplication.objects.filter(program=program).count() == 2
        assert Organization.objects.filter(pk=source.pk).exists()

    def test_a_conflict_is_reported_with_both_statuses(self, source, target):
        program = ProgramFactory(name="Nutrition Pilot")
        ProgramApplicationFactory(program=program, organization=source, status=Status.ACCEPTED)
        ProgramApplicationFactory(program=program, organization=target, status=Status.REJECTED)

        with pytest.raises(MergeNotAllowed) as error:
            merge_organizations(source, target, merged_by=UserFactory())

        message = str(error.value)
        assert f"{source.slug}: accepted" in message
        assert f"{target.slug}: rejected" in message

    def test_application_to_a_program_the_target_now_owns_is_removed(self, source, target):
        program = ProgramFactory(organization=source)
        ProgramApplicationFactory(program=program, organization=target)

        summary = merge_organizations(source, target, merged_by=UserFactory())

        program.refresh_from_db()
        assert program.organization == target
        assert not ProgramApplication.objects.filter(program=program).exists()
        assert summary.self_program_applications_removed == 1


class TestSolicitationApplications:
    def test_application_to_the_same_solicitation_is_rejected(self, source, target):
        solicitation = SolicitationFactory(title="Malaria RFP")
        SolicitationApplicationFactory(solicitation=solicitation, organization=source)
        SolicitationApplicationFactory(solicitation=solicitation, organization=target)

        with pytest.raises(MergeNotAllowed, match="Malaria RFP"):
            merge_organizations(source, target, merged_by=UserFactory())

        assert SolicitationApplication.objects.filter(solicitation=solicitation).count() == 2
        assert Organization.objects.filter(pk=source.pk).exists()

    @pytest.mark.parametrize(
        ("poster", "applicant"),
        [("source", "target"), ("target", "source")],
        ids=["source_posted", "target_posted"],
    )
    def test_application_to_a_solicitation_the_target_would_own_is_rejected(self, source, target, poster, applicant):
        organizations = {"source": source, "target": target}
        solicitation = SolicitationFactory(title="Malaria RFP", organization=organizations[poster])
        SolicitationApplicationFactory(solicitation=solicitation, organization=organizations[applicant])

        with pytest.raises(MergeNotAllowed, match="Malaria RFP"):
            merge_organizations(source, target, merged_by=UserFactory())

        assert Organization.objects.filter(pk=source.pk).exists()


class TestSolicitationInvitations:
    def test_source_only_invitation_moves(self, source, target):
        invitation = SolicitationInvitationFactory(organization=source)

        summary = merge_organizations(source, target, merged_by=UserFactory())

        invitation.refresh_from_db()
        assert invitation.organization == target
        assert summary.solicitation_invitations_moved == 1
        assert summary.solicitation_invitations_deduped == 0

    def test_invitation_to_the_same_solicitation_is_deduped(self, source, target):
        solicitation = SolicitationFactory()
        SolicitationInvitationFactory(solicitation=solicitation, organization=source)
        target_invitation = SolicitationInvitationFactory(solicitation=solicitation, organization=target)

        summary = merge_organizations(source, target, merged_by=UserFactory())

        assert list(SolicitationInvitation.objects.filter(solicitation=solicitation)) == [target_invitation]
        assert summary.solicitation_invitations_deduped == 1


class TestMemberships:
    def test_source_only_membership_moves(self, source, target):
        membership = MembershipFactory(organization=source, role="member")

        summary = merge_organizations(source, target, merged_by=UserFactory())

        membership.refresh_from_db()
        assert membership.organization == target
        assert summary.memberships_moved == 1
        assert summary.memberships_discarded == 0

    def test_target_role_wins_when_the_user_is_in_both(self, source, target):
        user = UserFactory()
        MembershipFactory(organization=source, user=user, role="admin")
        MembershipFactory(organization=target, user=user, role="viewer")

        summary = merge_organizations(source, target, merged_by=UserFactory())

        membership = UserOrganizationMembership.objects.get(user=user)
        assert membership.organization == target
        assert membership.role == "viewer"
        assert summary.memberships_moved == 0
        assert summary.memberships_discarded == 1


class TestPendingInvites:
    def test_pending_invite_moves(self, source, target):
        invite = OrganizationInviteFactory(organization=source, email="new@example.com")

        summary = merge_organizations(source, target, merged_by=UserFactory())

        invite.refresh_from_db()
        assert invite.organization == target
        assert summary.invites_moved == 1

    @pytest.mark.parametrize(
        "not_live",
        [
            pytest.param(lambda: {"status": OrganizationInvite.Status.ACCEPTED}, id="accepted"),
            pytest.param(lambda: {"status": OrganizationInvite.Status.REVOKED}, id="revoked"),
            pytest.param(
                lambda: {"date_modified": timezone.now() - timedelta(days=OrganizationInvite.EXPIRY_DAYS + 1)},
                id="expired",
            ),
        ],
    )
    def test_invite_that_is_not_live_is_discarded(self, source, target, not_live):
        invite = OrganizationInviteFactory(organization=source)
        # date_modified is auto_now, so bypass save() to set these.
        OrganizationInvite.objects.filter(pk=invite.pk).update(**not_live())

        summary = merge_organizations(source, target, merged_by=UserFactory())

        # The row check alone cannot fail: OrganizationInvite.organization is CASCADE,
        # so source.delete() removes it either way. The counters are what discriminate.
        assert (summary.invites_moved, summary.invites_discarded) == (0, 1)
        assert not OrganizationInvite.objects.filter(pk=invite.pk).exists()

    def test_invite_colliding_with_a_target_invite_is_discarded(self, source, target):
        source_invite = OrganizationInviteFactory(organization=source, email="dup@example.com")
        target_invite = OrganizationInviteFactory(organization=target, email="dup@example.com")

        summary = merge_organizations(source, target, merged_by=UserFactory())

        assert not OrganizationInvite.objects.filter(pk=source_invite.pk).exists()
        assert OrganizationInvite.objects.filter(pk=target_invite.pk).exists()
        assert summary.invites_discarded == 1

    def test_invite_for_an_existing_target_member_is_discarded(self, source, target):
        member = UserFactory(email="member@example.com")
        MembershipFactory(organization=target, user=member, role="admin")
        invite = OrganizationInviteFactory(organization=source, email="member@example.com")

        summary = merge_organizations(source, target, merged_by=UserFactory())

        assert (summary.invites_moved, summary.invites_discarded) == (0, 1)
        assert not OrganizationInvite.objects.filter(pk=invite.pk).exists()
        assert UserOrganizationMembership.objects.get(user=member).role == "admin"

    def test_invite_for_a_member_moved_by_this_merge_is_discarded(self, source, target):
        """Proves invites are handled after memberships, not before."""
        member = UserFactory(email="mover@example.com")
        MembershipFactory(organization=source, user=member, role="member")
        OrganizationInviteFactory(organization=source, email="mover@example.com")

        summary = merge_organizations(source, target, merged_by=UserFactory())

        assert (summary.invites_moved, summary.invites_discarded) == (0, 1)
        assert not OrganizationInvite.objects.filter(email="mover@example.com").exists()
        assert UserOrganizationMembership.objects.get(user=member).organization == target


class TestFeatureFlags:
    def setup_method(self):
        cache.clear()

    @pytest.mark.parametrize(
        ("held_by", "survivors", "flags_cleared"),
        [
            pytest.param(["source"], [], 1, id="source_only"),
            pytest.param(["source", "target"], ["target"], 1, id="shared"),
            pytest.param(["target"], ["target"], 0, id="target_only"),
        ],
    )
    def test_a_flag_keeps_only_its_target_membership(self, source, target, held_by, survivors, flags_cleared):
        organizations = {"source": source, "target": target}
        flag = FlagFactory()
        flag.organizations.add(*[organizations[name] for name in held_by])

        summary = merge_organizations(source, target, merged_by=UserFactory())

        assert list(flag.organizations.all()) == [organizations[name] for name in survivors]
        assert summary.flags_cleared == flags_cleared

    def test_flag_organization_cache_is_flushed(self, source, target):
        flag = FlagFactory()
        flag.organizations.add(source)
        assert flag.is_active_for(source) is True  # populates flag:<name>:organizations

        cache_key = keyfmt(get_setting("FLAG_ORGANIZATIONS_CACHE_KEY", "flag:%s:organizations"), flag.name)
        # Asserted so that a no-op cache fails loudly instead of passing vacuously.
        assert get_cache().get(cache_key) == {source.pk}

        merge_organizations(source, target, merged_by=UserFactory())

        assert get_cache().get(cache_key) is None


class TestCachedOpp:
    """
    ``get_cached_opp`` caches the opportunity with its program's organization attached for 24h.
    """

    def setup_method(self):
        cache.clear()

    @pytest.fixture
    def delivered_opportunity(self, source):
        program = ProgramFactory(organization=source)
        return OpportunityFactory(organization=OrganizationFactory(), program=program)

    @pytest.mark.parametrize(
        ("make_opportunity", "organization_id"),
        [
            pytest.param(
                lambda org: OpportunityFactory(organization=org),
                lambda opp: opp.organization_id,
                id="organization",
            ),
            pytest.param(
                lambda org: OpportunityFactory(supervising_organization=org),
                lambda opp: opp.supervising_organization_id,
                id="supervising_organization",
            ),
            pytest.param(
                lambda org: OpportunityFactory(program=ProgramFactory(organization=org)),
                lambda opp: opp.program.organization_id,
                id="program__organization",
            ),
            pytest.param(
                lambda org: OpportunityFactory(program=ProgramFactory(funder=org)),
                lambda opp: opp.program.funder_id,
                id="program__funder",
            ),
        ],
    )
    def test_every_organization_the_cached_row_references_is_refreshed(
        self, source, funder_target, make_opportunity, organization_id
    ):
        """One case per clause in _opportunities_linked_to_source."""
        opp_id = str(make_opportunity(source).pk)
        assert organization_id(get_cached_opp(opp_id)) == source.pk

        _merge_and_run_commit_hooks(source, funder_target)

        assert organization_id(get_cached_opp(opp_id)) == funder_target.pk

    def test_every_form_of_the_identifier_is_cleared(self, source, target, delivered_opportunity):
        opp_ids = [
            delivered_opportunity.pk,
            str(delivered_opportunity.pk),
            delivered_opportunity.opportunity_id,
            str(delivered_opportunity.opportunity_id),
        ]
        for opp_id in opp_ids:
            assert get_cached_opp(opp_id).program.organization == source

        _merge_and_run_commit_hooks(source, target)

        for opp_id in opp_ids:
            assert get_cached_opp.get_cached_value(opp_id) is Ellipsis, f"{opp_id!r} was left cached"

    def test_an_unrelated_opportunity_stays_cached(self, source, target):
        unrelated = OpportunityFactory()
        assert get_cached_opp(str(unrelated.pk)) is not None

        _merge_and_run_commit_hooks(source, target)

        assert get_cached_opp.get_cached_value(str(unrelated.pk)) is not Ellipsis

    def test_cache_survives_a_rolled_back_merge(self, source, target, delivered_opportunity, failing_merge):
        opp_id = str(delivered_opportunity.pk)
        assert get_cached_opp(opp_id).program.organization == source

        with pytest.raises(RuntimeError, match="boom"):
            _merge_and_run_commit_hooks(source, target)

        assert get_cached_opp.get_cached_value(opp_id) is not Ellipsis


def _merge_and_run_commit_hooks(source, target):
    with TestCase.captureOnCommitCallbacks(execute=True):
        return merge_organizations(source, target, merged_by=UserFactory())


def _incoming_relation_labels():
    """Every relation that points at Organization, as ``app.Model.field`` strings.

    ``include_hidden=True`` matters: a foreign key declared with
    ``related_name="+"`` is otherwise invisible here, and would slip past the
    coverage test below without ever being handled by the merge. Auto-created
    M2M through models are skipped because they are an implementation detail of
    the M2M field itself, which is listed in its own right.
    """
    labels = set()
    for relation in Organization._meta.get_fields(include_hidden=True):
        if not (relation.is_relation and relation.auto_created and not relation.concrete):
            continue
        related_field = relation.field
        if related_field.model._meta.auto_created:
            continue
        labels.add(f"{related_field.model._meta.label}.{related_field.name}")
    return labels


class TestRelationCoverage:
    def test_every_relation_to_organization_is_accounted_for(self):
        assert _incoming_relation_labels() == HANDLED_RELATIONS | SKIPPED_RELATIONS, (
            "The set of relations to Organization has changed. Handle any new relation in "
            "merge_organizations and add it to HANDLED_RELATIONS, or add it to SKIPPED_RELATIONS "
            "if the merge should deliberately leave it pointing at the source — or drop the stale entry."
        )

    def test_nothing_still_references_the_source_afterwards(self, source, funder_target):
        source_pk = source.pk
        OpportunityFactory(organization=source)
        OpportunityFactory(supervising_organization=source)
        CommCareAppFactory(organization=source)
        PaymentFactory(organization=source)
        ProgramFactory(organization=source)
        ProgramFactory(funder=source)
        ProgramApplicationFactory(organization=source)
        MembershipFactory(organization=source, role="member")
        OrganizationInviteFactory(organization=source, email="pending@example.com")
        LabsRecord.objects.create(experiment="merge-test", type="note", data={}, organization=source)
        SolicitationFactory(organization=source)
        SolicitationApplicationFactory(organization=source)
        SolicitationInvitationFactory(organization=source)

        merge_organizations(source, funder_target, merged_by=UserFactory())

        dangling = []
        for relation in Organization._meta.get_fields(include_hidden=True):
            if not (relation.is_relation and relation.auto_created and not relation.concrete):
                continue
            related_field = relation.field
            if related_field.model._meta.auto_created:
                continue
            label = f"{related_field.model._meta.label}.{related_field.name}"
            if label in SKIPPED_RELATIONS:
                continue
            remaining = related_field.model._default_manager.filter(**{related_field.name: source_pk}).count()
            if remaining:
                dangling.append(f"{label}={remaining}")

        assert dangling == []


class TestRollback:
    def test_any_error_rolls_the_whole_merge_back(self, target, failing_merge):
        source = OrganizationFactory(name="Rollback Source", funder=True)
        opportunity = OpportunityFactory(organization=source)
        membership = MembershipFactory(organization=source, role="member")

        with pytest.raises(RuntimeError, match="boom"):
            merge_organizations(source, target, merged_by=UserFactory())

        assert Organization.objects.filter(pk=source.pk).exists()
        opportunity.refresh_from_db()
        assert opportunity.organization == source
        membership.refresh_from_db()
        assert membership.organization == source
        target.refresh_from_db()
        assert target.funder is False


class TestRelationCounts:
    def test_every_handled_relation_is_counted(self, source):
        """The admin confirmation page cannot under-report a relation the merge knows about."""
        assert set(relation_counts(source)) == set(HANDLED_RELATIONS)

    def test_only_rows_pointing_at_this_organization_are_counted(self, source, target):
        OpportunityFactory(organization=source)
        OpportunityFactory(organization=source)
        OpportunityFactory(organization=target)

        assert relation_counts(source)["opportunity.Opportunity.organization"] == 2

    def test_many_to_many_relations_are_counted(self, source):
        flag = FlagFactory()
        flag.organizations.add(source)

        assert relation_counts(source)["flags.Flag.organizations"] == 1
