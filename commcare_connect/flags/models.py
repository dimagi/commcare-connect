from django.db import models, transaction
from django.db.models import Exists, OuterRef
from django.db.models.signals import m2m_changed
from django.utils.translation import gettext_lazy
from waffle.models import CACHE_EMPTY, AbstractUserFlag
from waffle.utils import get_cache, get_setting, keyfmt

from commcare_connect.opportunity.models import Opportunity
from commcare_connect.organization.models import Organization
from commcare_connect.program.models import Program


# See https://waffle.readthedocs.io/en/stable/types/flag.html#custom-flag-models
class Flag(AbstractUserFlag):
    # Mapping of relation names to their cache key settings (key name, default value)
    RELATION_CACHE_KEYS = {
        "organizations": ("FLAG_ORGANIZATIONS_CACHE_KEY", "flag:%s:organizations"),
        "opportunities": ("FLAG_OPPORTUNITIES_CACHE_KEY", "flag:%s:opportunities"),
        "programs": ("FLAG_PROGRAMS_CACHE_KEY", "flag:%s:programs"),
    }

    organizations = models.ManyToManyField(
        Organization,
        blank=True,
        verbose_name=gettext_lazy("Organizations"),
        help_text=gettext_lazy("Activate this flag for these organizations."),
    )
    opportunities = models.ManyToManyField(
        Opportunity,
        blank=True,
        help_text="Activate this flag for these opportunities.",
    )
    programs = models.ManyToManyField(
        Program,
        blank=True,
        help_text="Activate this flag for these programs.",
    )

    def get_flush_keys(self, flush_keys=None):
        flush_keys = super().get_flush_keys(flush_keys)
        for key_name, default_value in self.RELATION_CACHE_KEYS.values():
            cache_key = get_setting(key_name, default_value)
            flush_keys.append(keyfmt(cache_key, self.name))

        return flush_keys

    @classmethod
    def active_flags_for_user(cls, user, include_role_flags=False):
        # Each relation path is checked via a correlated EXISTS subquery rather than
        # joining all of them into the same query — joining organizations, opportunities
        # (via opportunityaccess) and programs together in one query multiplies their
        # join cardinalities against each other, causing an expensive row fan-out that
        # .distinct() then has to collapse. EXISTS keeps each check independent and
        # index-driven, with no fan-out and no need for distinct().
        organization_membership = Exists(
            cls.organizations.through.objects.filter(flag_id=OuterRef("pk"), organization__members=user)
        )
        opportunity_access = Exists(
            cls.opportunities.through.objects.filter(flag_id=OuterRef("pk")).filter(
                models.Q(opportunity__organization__members=user) | models.Q(opportunity__opportunityaccess__user=user)
            )
        )
        program_membership = Exists(
            cls.programs.through.objects.filter(flag_id=OuterRef("pk"), program__organization__members=user)
        )

        filters = models.Q(users=user) | organization_membership | opportunity_access | program_membership

        if include_role_flags:
            filters |= models.Q(everyone=True)
            if user.is_staff:
                filters |= models.Q(staff=True)
            if user.is_superuser:
                filters |= models.Q(superusers=True)

        return cls.objects.filter(filters)

    def is_active_for(self, obj: Organization | Opportunity | Program):
        # A transient/unsaved Flag (e.g. waffle's default for a missing flag) has no
        # primary key
        if self.pk is None:
            return False
        if isinstance(obj, Organization):
            organization_ids = self._get_ids_for_relation("organizations")
            return obj.pk in organization_ids
        elif isinstance(obj, Opportunity):
            opportunity_ids = self._get_ids_for_relation("opportunities")
            return obj.pk in opportunity_ids
        elif isinstance(obj, Program):
            program_ids = self._get_ids_for_relation("programs")
            return obj.pk in program_ids

        return False

    def _get_ids_for_relation(self, relation_name):
        """Get cached IDs for a relation using its configured cache keys."""
        key_name, default_value = self.RELATION_CACHE_KEYS[relation_name]
        cache_key = get_setting(key_name, default_value)
        return self._get_relation_ids(relation_name, cache_key)

    def _get_relation_ids(self, relation_name, cache_key_template):
        """Generic method to get cached IDs for a ManyToMany relationship."""
        cache = get_cache()
        cache_key = keyfmt(cache_key_template, self.name)
        cached = cache.get(cache_key)
        if cached == CACHE_EMPTY:
            return set()
        if cached:
            return cached

        relation = getattr(self, relation_name)
        ids = set(relation.all().values_list("pk", flat=True))
        if not ids:
            cache.add(cache_key, CACHE_EMPTY)
            return set()

        cache.add(cache_key, ids)
        return ids

    def is_active(self, request, read_only: bool = False) -> bool:
        if super().is_active(request, read_only):
            return True

        opportunity = getattr(request, "opportunity", None)
        if opportunity and self.is_active_for(opportunity):
            return True
        if opportunity and self.is_active_for(opportunity.program):
            return True
        org = getattr(request, "org", None)
        if org and self.is_active_for(org):
            return True

        return False


def flag_on_for_opportunity(flag_name: str) -> models.Q:
    """For an Opportunity queryset: whether the flag is on for each opportunity, because it is set on the
    opportunity, its program, its organization or its supervising organization. Reads the database, not waffle's
    cache. Waffle checks the organization in the page's URL, which may be either of those two organizations."""
    return (
        Exists(Flag.opportunities.through.objects.filter(flag__name=flag_name, opportunity_id=OuterRef("pk")))
        | Exists(Flag.programs.through.objects.filter(flag__name=flag_name, program_id=OuterRef("program_id")))
        | Exists(
            Flag.organizations.through.objects.filter(flag__name=flag_name).filter(
                models.Q(organization_id=OuterRef("organization_id"))
                | models.Q(organization_id=OuterRef("supervising_organization_id"))
            )
        )
    )


def _flush_flag_relation_cache(sender, instance, action, **kwargs):
    from waffle.signals import flag_membership_changed

    flag_membership_changed(sender, instance, action, **kwargs)
    # That flush runs before the transaction commits, so a request reading in between caches the old
    # state again. Flush once more after the commit, as waffle does on save.
    if action in ("post_add", "post_remove"):
        flags = [instance] if isinstance(instance, Flag) else Flag.objects.filter(pk__in=kwargs["pk_set"])
        for flag in flags:
            transaction.on_commit(flag.flush)


# Ties the custom flag relationships to the m2m_changed signal
# to ensure flag's cache is cleared after editing
for _relation in ("organizations", "opportunities", "programs"):
    m2m_changed.connect(
        _flush_flag_relation_cache,
        sender=getattr(Flag, _relation).through,
        dispatch_uid=f"commcare_connect.flag.{_relation}.through",
    )
