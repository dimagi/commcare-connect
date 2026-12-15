from django.core.files.uploadedfile import SimpleUploadedFile
from django.urls import resolve, reverse
from django.utils.timezone import localtime
from waffle import switch_is_active

from commcare_connect.flags.switch_names import SOLICITATIONS
from commcare_connect.solicitation.forms import answer_field_name
from commcare_connect.solicitation.models import Solicitation, SolicitationApplication, SolicitationInvitation
from commcare_connect.solicitation.tasks import update_solicitation_statuses

from .form_data import management_form
from .setup import delivery_type as get_delivery_type

DEADLINE_FORMAT = "%Y-%m-%dT%H:%M"
# Weights must total 100 for the publish page to accept the solicitation.
CRITERIA = (("Technical approach", 60), ("Cost", 40))


class SolicitationSteps:
    """RFPs and EOIs, created by submitting the program manager's solicitation pages as ``pm_admin``."""

    def solicitation(self, pm_org, spec, *, publish=True, go_live=None):
        """Create a solicitation owned by ``pm_org``, filled in from ``spec``, through the "New solicitation" pages.

        Submits the details, evaluation criteria and questions pages and, when ``publish`` is true, the review page:
        published now, or scheduled to go live at ``go_live`` when given. Otherwise it stays a draft. Returns the
        ``Solicitation``.
        """
        require_solicitations_switch()
        browser = self.browser(self.pm_admin)
        with self.step():
            response = browser.post(
                reverse("solicitation:create", args=(pm_org.slug,)),
                _details_data(spec),
            )
            solicitation = Solicitation.objects.get(solicitation_id=resolve(response.url).kwargs["solicitation_id"])
            step_args = (pm_org.slug, solicitation.solicitation_id)
            browser.post(reverse("solicitation:criteria", args=step_args), _criteria_data())
            browser.post(
                reverse("solicitation:questions", args=step_args), _questions_data(solicitation, spec.questions)
            )
            if publish:
                browser.post(reverse("solicitation:publish", args=step_args), _publish_data(go_live))
            solicitation.refresh_from_db()
            self.log(f"Created {solicitation.get_status_display().lower()} solicitation {solicitation.title}")
        self.link(f"Solicitations of {pm_org.name}", reverse("solicitation:list", args=(pm_org.slug,)))
        return solicitation

    def invite_to_solicitation(self, solicitation, orgs):
        """Invite ``orgs`` to ``solicitation`` on its "Invited organizations" page; each org's members are emailed."""
        require_solicitations_switch()
        url = reverse("solicitation:invitations", args=(solicitation.organization.slug, solicitation.solicitation_id))
        with self.step():
            self.browser(self.pm_admin).post(url, {"organizations": [org.pk for org in orgs]})
            self.log(f"Invited {', '.join(org.slug for org in orgs)} to {solicitation.title}")
        return list(SolicitationInvitation.objects.filter(solicitation=solicitation, organization__in=orgs))

    def apply_to_solicitation(self, solicitation, org, *, submit=True):
        """Apply to ``solicitation`` as ``org`` on its Apply page, as ``nm_admin``, who must be an admin of ``org``.

        Answers every required question and uploads a file to every file question, leaving other optional ones blank;
        ``submit`` presses Submit, otherwise Save draft. Returns the application.
        """
        require_solicitations_switch()
        url = solicitation.apply_url()
        data = _answers_data(solicitation) | {"applying_as": org.slug, "submit" if submit else "save": ""}
        with self.step():
            browser = self.browser(self.nm_admin)
            # The page applies as the current organization; opening one of its pages makes it current.
            browser.get(reverse("organization:home", args=(org.slug,)))
            browser.post(url, data)
            application = SolicitationApplication.objects.get(solicitation=solicitation, organization=org)
            self.log(
                f"{org.slug} {'submitted' if submit else 'saved a draft of'} its application to {solicitation.title}"
            )
        self.link(f"Applications of {org.name}", reverse("my_applications:list", args=(org.slug,)))
        return application

    def withdraw_application(self, application):
        """Withdraw ``application`` from its page as ``nm_admin``, an admin of the organization that applied."""
        require_solicitations_switch()
        url = reverse("my_applications:withdraw", args=(application.organization.slug, application.application_id))
        with self.step():
            self.browser(self.nm_admin).post(url)
            application.refresh_from_db()
            self.log(f"{application.organization.slug} withdrew its application to {application.solicitation.title}")
        return application

    def close_expired_solicitations(self):
        """Run the hourly task that closes solicitations whose deadline has passed, as Celery beat would.

        Like the real task it closes every expired solicitation in the database, not only the scenario's, and takes
        live every scheduled one whose go-live date has passed.
        """
        with self.step():
            update_solicitation_statuses()
            self.log("Closed expired solicitations")


def require_solicitations_switch():
    """Every solicitation page is behind the switch and answers 404 while it is off.

    Scenarios call it before their first step too, so they refuse before building anything.
    """
    if not switch_is_active(SOLICITATIONS):
        raise RuntimeError(
            f"The {SOLICITATIONS!r} waffle switch is off, so the solicitation pages don't exist. Turn it on with "
            f"`./manage.py waffle_switch {SOLICITATIONS} on --create`, then rerun."
        )


def _details_data(spec):
    """The details page as a program manager fills it in; ``public`` is its toggle, which posts only when on."""
    budget_min, budget_max = spec.budget
    data = {
        "title": spec.title,
        "type": spec.type,
        "description": f"{spec.title}: the scope of work, written by the simulation.",
        "budget_min": budget_min,
        "budget_max": budget_max,
        "currency": spec.currency,
        "country": spec.country,
        "delivery_type": get_delivery_type(spec.delivery_type).pk,
        # The page reads the deadline in the current time zone (UTC), so post it in that zone.
        "application_deadline": localtime(spec.deadline).strftime(DEADLINE_FORMAT),
        "estimated_scale": "5,000 households in 3 districts",
        "contact_email": "solicitations@simulation.local",
        "hide_scores_until_submit": "on",
    }
    if spec.public:
        data["public"] = "on"
    if spec.program:
        data["program"] = spec.program.pk
    return data


def _publish_data(go_live):
    """The review page's Schedule toggle, which posts only when on, with the go-live date in UTC like the deadline."""
    if go_live is None:
        return {}
    return {"schedule": "on", "go_live_date": localtime(go_live).strftime(DEADLINE_FORMAT)}


def _criteria_data():
    data = management_form("criteria", total=len(CRITERIA), max_num=1000)
    for index, (label, weight) in enumerate(CRITERIA):
        data |= {f"criteria-{index}-label": label, f"criteria-{index}-weight": weight}
    return data


def _questions_data(solicitation, questions):
    """``questions`` in order. The first ones are each linked to a criterion, in order; any after those to none."""
    criteria = list(solicitation.criteria.order_by("pk"))
    data = management_form("questions", total=len(questions), max_num=1000)
    for index, question in enumerate(questions):
        data |= {
            f"questions-{index}-text": question.text,
            f"questions-{index}-question_type": question.type,
        }
        if question.required:
            data[f"questions-{index}-required"] = "on"
        if index < len(criteria):
            data[f"questions-{index}-criterion"] = criteria[index].pk
    return data


# Answers to required questions, by question type.
ANSWERS = {"text": "Our team has delivered similar work in three districts.", "number": "40"}


def _answers_data(solicitation):
    """An answer to each required question and a file for each file question, of the kind its type asks for."""
    data = {}
    for question in solicitation.questions.all():
        if question.question_type == "file":
            data[answer_field_name(question)] = SimpleUploadedFile(
                "budget.pdf", b"%PDF-1.4 simulated budget", content_type="application/pdf"
            )
        elif question.required:
            data[answer_field_name(question)] = ANSWERS[question.question_type]
    return data
