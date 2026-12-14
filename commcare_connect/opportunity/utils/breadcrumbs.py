from django.urls import reverse


def opportunity_breadcrumbs(org_slug, opportunity, *crumbs):
    """The "Opportunities" and opportunity crumbs that start an opportunity page's breadcrumbs, then `crumbs`."""
    return [
        {"title": "Opportunities", "url": reverse("opportunity:list", args=(org_slug,))},
        {"title": opportunity.name, "url": reverse("opportunity:detail", args=(org_slug, opportunity.opportunity_id))},
        *crumbs,
    ]
