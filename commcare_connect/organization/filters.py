from operator import attrgetter

import django_filters
from django import forms
from django.db.models import Q
from django.utils.translation import gettext_lazy as _

from commcare_connect.opportunity.models import Country, DeliveryType
from commcare_connect.organization.interventions import delivered_any
from commcare_connect.organization.models import Organization, OrganizationStatus, PrimarySector
from commcare_connect.solicitation.models import Solicitation
from commcare_connect.utils.filters import CSRFExemptForm


class ToggleInput(forms.CheckboxInput):
    """A toggle switch that is on only for the value a ticked checkbox submits; any other value means off."""

    ON_VALUE = "on"

    def __init__(self, attrs=None):
        super().__init__(attrs={"class": "simple-toggle"} | (attrs or {}))

    def value_from_datadict(self, data, files, name):
        # CheckboxInput treats any non-empty value other than "false" as ticked.
        return data.get(name) == self.ON_VALUE


class ToggleFilter(django_filters.BooleanFilter):
    """A boolean filter shown as a toggle switch, filtering on True when on and on `off_value` when off.

    An `off_value` of None leaves the rows unfiltered while the toggle is off.
    """

    def __init__(self, *args, off_value=None, **kwargs):
        kwargs.setdefault("widget", ToggleInput())
        super().__init__(*args, **kwargs)
        self.off_value = off_value

    def filter(self, qs, value):
        # An unticked checkbox submits False, which stands for "off" rather than a value to filter on.
        return super().filter(qs, True if value else self.off_value)


class AlwaysBoundFilterSet(django_filters.FilterSet):
    """Applies its filters even without data, so each filter's default holds on a plain visit to a listing."""

    def __init__(self, data=None, *args, **kwargs):
        # A filterset with no data skips filtering altogether.
        super().__init__(data if data is not None else {}, *args, **kwargs)


class DirectoryFilterSet(AlwaysBoundFilterSet):
    """A filterset for an LLO Directory listing, with a search box each subclass matches in `filter_by_search_term`."""

    search = django_filters.CharFilter(
        method="filter_by_search_term",
        label=_("Search"),
        widget=forms.TextInput(attrs={"placeholder": _("Search"), "class": "rounded-lg"}),
    )

    def filter_by_search_term(self, queryset, name, value):
        raise NotImplementedError


class OrganizationFilterSet(DirectoryFilterSet):
    countries = django_filters.ModelMultipleChoiceFilter(
        queryset=Country.objects.order_by("name"),
        label=_("Countries"),
        widget=forms.SelectMultiple(attrs={"data-tomselect": "1", "placeholder": _("All Countries")}),
    )
    primary_sectors = django_filters.ModelMultipleChoiceFilter(
        queryset=PrimarySector.objects.order_by("name"),
        label=_("Sectors"),
        widget=forms.SelectMultiple(attrs={"data-tomselect": "1", "placeholder": _("All Sectors")}),
    )
    interventions = django_filters.ModelMultipleChoiceFilter(
        queryset=DeliveryType.objects.order_by("name"),
        method="filter_by_interventions",
        label=_("Interventions"),
        widget=forms.SelectMultiple(attrs={"data-tomselect": "1", "placeholder": _("All Interventions")}),
    )
    status = django_filters.MultipleChoiceFilter(
        choices=OrganizationStatus.choices,
        label=_("Status"),
        widget=forms.SelectMultiple(attrs={"data-tomselect": "1", "placeholder": _("Any Status")}),
    )
    test = ToggleFilter(field_name="is_test", label=_("Test"), off_value=False)

    class Meta:
        form = CSRFExemptForm

    def filter_by_search_term(self, queryset, name, value):
        return queryset.filter(
            Q(name__icontains=value)
            | Q(short_name__icontains=value)
            | Q(countries__name__icontains=value)
            | Q(primary_sectors__name__icontains=value)
        ).distinct()

    def filter_by_interventions(self, queryset, name, value):
        return queryset.filter(delivered_any(value)) if value else queryset


class ContactFilterSet(DirectoryFilterSet):
    countries = django_filters.ModelMultipleChoiceFilter(
        field_name="organization__countries",
        queryset=Country.objects.order_by("name"),
        label=_("Countries"),
        widget=forms.SelectMultiple(attrs={"data-tomselect": "1", "placeholder": _("All Countries")}),
    )
    organization_status = django_filters.MultipleChoiceFilter(
        field_name="organization__status",
        choices=OrganizationStatus.choices,
        label=_("Organization Status"),
        widget=forms.SelectMultiple(attrs={"data-tomselect": "1", "placeholder": _("Any Status")}),
    )
    main_poc = ToggleFilter(field_name="is_main_poc", label=_("Main Point of Contact"))
    archived = ToggleFilter(field_name="is_archived", label=_("Archived"), off_value=False)
    organization_test = ToggleFilter(field_name="organization__is_test", label=_("Test"), off_value=False)

    class Meta:
        form = CSRFExemptForm

    def filter_by_search_term(self, queryset, name, value):
        return queryset.filter(
            Q(name__icontains=value) | Q(organization__name__icontains=value) | Q(email__icontains=value)
        )


class SolicitationDirectoryFilterSet(DirectoryFilterSet):
    organization = django_filters.ModelMultipleChoiceFilter(
        queryset=Organization.objects.filter(program_manager=True).order_by("name"),
        label=_("Organization"),
        widget=forms.SelectMultiple(attrs={"data-tomselect": "1", "placeholder": _("All Organizations")}),
    )
    type = django_filters.MultipleChoiceFilter(
        # EOI or RFP, as the listing shows them.
        choices=[(solicitation_type.value, solicitation_type.name) for solicitation_type in Solicitation.Type],
        label=_("Type"),
        widget=forms.SelectMultiple(attrs={"data-tomselect": "1", "placeholder": _("Any Type")}),
    )
    status = django_filters.MultipleChoiceFilter(
        choices=Solicitation.Status.choices,
        label=_("Status"),
        widget=forms.SelectMultiple(attrs={"data-tomselect": "1", "placeholder": _("Any Status")}),
    )
    organization_test = ToggleFilter(field_name="organization__is_test", label=_("Test"), off_value=False)

    class Meta:
        form = CSRFExemptForm

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Organization.__str__ is its slug; staff pick organizations by name.
        self.form.fields["organization"].label_from_instance = attrgetter("name")

    def filter_queryset(self, queryset):
        # Only program manager organizations' solicitations, the ones the organization filter can pick.
        return super().filter_queryset(queryset.filter(organization__program_manager=True))

    def filter_by_search_term(self, queryset, name, value):
        return queryset.filter(
            Q(title__icontains=value) | Q(organization__name__icontains=value) | Q(program__name__icontains=value)
        )
