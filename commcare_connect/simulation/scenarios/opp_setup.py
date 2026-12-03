"""Opportunities in each setup state: a draft never finalized, an active one, one that has ended, one with
several payment units and verification rules, and two without a Learn app (one with workers, so its Learn app
choice is locked)."""

import datetime
from decimal import Decimal

from django.urls import reverse

from commcare_connect.flags.flag_names import LEARN_LESS_OPPORTUNITIES
from commcare_connect.simulation.constants import DELIVER_UNIT_SLUGS
from commcare_connect.simulation.steps import PaymentUnitSpec

from . import _common

TITLE = "Opp Setup"
ORG_NAMES = _common.org_names(TITLE)

# Started soon after the network manager joined the program, and ended last week.
ENDED_DAYS_AGO = 40
ENDED_RUN_DAYS = 33
MULTI_UNIT_PAYMENT_UNITS = [
    PaymentUnitSpec(name="Household visit", amount=Decimal("5"), deliver_units=[DELIVER_UNIT_SLUGS[0]]),
    PaymentUnitSpec(
        name="Child screening",
        amount=Decimal("8"),
        org_amount=Decimal("2"),
        max_total=30,
        max_daily=8,
        deliver_units=[DELIVER_UNIT_SLUGS[1]],
    ),
]


def build(sim, *, small):
    program, nm_org = _common.program(sim, TITLE)
    ended_start = _common.days_ago(ENDED_DAYS_AGO).date()
    _common.opportunity(
        sim,
        program,
        nm_org,
        "Ended Opportunity",
        days=ENDED_DAYS_AGO,
        end_date=ended_start + datetime.timedelta(days=ENDED_RUN_DAYS),
    )
    _common.opportunity(sim, program, nm_org, "Active Opportunity")
    _common.opportunity(
        sim,
        program,
        nm_org,
        "Multi-unit Opportunity",
        payment_units=MULTI_UNIT_PAYMENT_UNITS,
        verification_flags={"duplicate": True, "gps": True, "location": 50},
        deliver_unit_flags={slug: {"duration": 3} for slug in DELIVER_UNIT_SLUGS},
    )
    # Set up last week and never finalized, so it has no budget or worker limit yet.
    _common.opportunity(sim, program, nm_org, "Draft Opportunity", days=7, finalize=False)
    _learn_less_opportunities(sim, program, nm_org)


def _learn_less_opportunities(sim, program, nm_org):
    """Pilot the learn_less_opportunities flag on the program and set up two opportunities without a Learn app.
    Workers invited to the second one lock its Learn app choice on the edit page; one of them has claimed it, which
    accepted their invite without a learning step."""
    with sim.at(_common.days_ago(_common.OPPORTUNITY_DAYS_AGO)):
        create_page = reverse("program:opportunity_init", args=(program.organization.slug, program.program_id))
        sim.enable_flag(LEARN_LESS_OPPORTUNITIES, programs=[program], checked_on=create_page)
    learn_less = _common.opportunity(sim, program, nm_org, "Learn-less Opportunity", uses_learn_app=False)
    locked = _common.opportunity(sim, program, nm_org, "Learn-less Opportunity with Workers", uses_learn_app=False)
    with sim.at(_common.days_ago(_common.INVITE_DAYS_AGO)):
        workers = sim.invite(locked, 2)
    with sim.at(_common.days_ago(_common.CLAIM_DAYS_AGO)):
        sim.claim(locked, workers[:1])
    _common.link_page(sim, locked, "workers", "opportunity:worker_list")
    for opportunity in (learn_less, locked):
        sim.link(
            f"{opportunity.name}: Apps (edit)",
            reverse(
                "program:opportunity_init_edit",
                args=(program.organization.slug, program.program_id, opportunity.opportunity_id),
            ),
        )
    sim.link(
        "New opportunity (Learn app toggle)",
        reverse("program:opportunity_init", args=(program.organization.slug, program.program_id)),
    )
