from datetime import UTC, date, timedelta

from django.utils.timezone import now
from factory import DictFactory, Faker, LazyAttribute, LazyFunction, SelfAttribute, SubFactory
from factory.django import DjangoModelFactory

from commcare_connect.commcarehq.tests.factories import HQServerFactory
from commcare_connect.opportunity.models import (
    SYSTEM_USER,
    AssignedTaskStatus,
    Country,
    Currency,
    Opportunity,
    VisitValidationStatus,
)
from commcare_connect.users.tests.factories import OrganizationFactory, UserFactory


class ApplicationFactory(DictFactory):
    id = Faker("pystr")
    name = Faker("name")
    domain = Faker("name")


class CommCareAppFactory(DjangoModelFactory):
    organization = SubFactory(OrganizationFactory)
    cc_domain = Faker("slug")
    cc_app_id = Faker("uuid4")
    name = Faker("name")
    description = Faker("text")
    passing_score = Faker("pyint", min_value=50, max_value=100, step=5)
    hq_server = SubFactory(HQServerFactory)

    class Meta:
        model = "opportunity.CommCareApp"


class HQApiKeyFactory(DjangoModelFactory):
    api_key = Faker("uuid4")
    user = SubFactory("commcare_connect.users.tests.factories.UserFactory")
    hq_server = SubFactory(HQServerFactory)

    class Meta:
        model = "opportunity.HQApiKey"


class DeliveryTypeFactory(DjangoModelFactory):
    name = Faker("name")
    slug = Faker("pystr")

    class Meta:
        model = "opportunity.DeliveryType"


class OpportunityFactory(DjangoModelFactory):
    opportunity_id = Faker("uuid4")
    organization = SubFactory(OrganizationFactory)
    name = Faker("name")
    description = Faker("text")
    short_description = Faker("pystr", max_chars=50)
    active = True
    learn_app = SubFactory(CommCareAppFactory, organization=SelfAttribute("..organization"))
    deliver_app = SubFactory(CommCareAppFactory, organization=SelfAttribute("..organization"))
    start_date = Faker("past_date")
    end_date = Faker("future_date")
    total_budget = Faker("pyint", min_value=1000, max_value=10000)
    api_key = SubFactory(HQApiKeyFactory)
    delivery_type = SubFactory(DeliveryTypeFactory)
    currency = LazyFunction(lambda: Currency.objects.get(code="USD"))
    country = LazyFunction(lambda: Country.objects.get(code="USA"))
    hq_server = SubFactory(HQServerFactory)
    program = SubFactory("commcare_connect.program.tests.factories.ProgramFactory")
    supervising_organization = LazyAttribute(lambda o: o.program.organization)

    class Meta:
        model = "opportunity.Opportunity"


class OpportunityAccessFactory(DjangoModelFactory):
    opportunity = SubFactory(OpportunityFactory)
    user = SubFactory("commcare_connect.users.tests.factories.MobileUserFactory")

    class Meta:
        model = "opportunity.OpportunityAccess"
        django_get_or_create = ["opportunity", "user"]


class OpportunityVerificationFlagsFactory(DjangoModelFactory):
    opportunity = SubFactory(OpportunityFactory)
    form_submission_start = None  # Default to None
    form_submission_end = None  # Default to None

    class Meta:
        model = "opportunity.OpportunityVerificationFlags"


class LearnModuleFactory(DjangoModelFactory):
    app = SubFactory(CommCareAppFactory)
    slug = Faker("pystr")
    name = Faker("name")
    description = Faker("text")
    time_estimate = Faker("pyint", min_value=1, max_value=10)
    time_estimate_minutes = LazyAttribute(lambda o: o.time_estimate * 60)

    class Meta:
        model = "opportunity.LearnModule"


class PaymentUnitFactory(DjangoModelFactory):
    opportunity = SubFactory(OpportunityFactory)
    name = Faker("name")
    description = Faker("text")
    amount = Faker("pyint", min_value=1, max_value=10)
    org_amount = Faker("pyint", min_value=0, max_value=10)
    max_daily = Faker("pyint", min_value=1, max_value=10)
    max_total = LazyAttribute(lambda o: o.max_daily * 2)

    # parent_payment_unit = SubFactory("commcare_connect.opportunity.tests.factories.PaymentUnitFactory")

    class Meta:
        model = "opportunity.PaymentUnit"


class PaymentUnitRateFactory(DjangoModelFactory):
    payment_unit = SubFactory(PaymentUnitFactory)
    flw_amount = Faker("pyint", min_value=1, max_value=10)
    org_amount = 0
    # The day after the unit's Initial Pay Rate, so the default row doesn't clash with it
    effective_from = LazyFunction(lambda: now().date() + timedelta(days=1))
    created_by = SYSTEM_USER
    modified_by = SYSTEM_USER

    class Meta:
        model = "opportunity.PaymentUnitRate"


def _deliver_unit_opportunity(unit):
    """The opportunity a unit created without one most likely belongs to.

    The payment unit's opportunity if it uses the unit's app, else the latest opportunity on the app,
    else the payment unit's opportunity, else a new opportunity on the app.
    """
    payment_unit_opportunity = unit.payment_unit.opportunity if unit.payment_unit else None
    if payment_unit_opportunity and payment_unit_opportunity.deliver_app_id == unit.app.id:
        return payment_unit_opportunity
    latest_using_app = Opportunity.objects.filter(deliver_app=unit.app).order_by("-id").first()
    # Last resort, as a SubFactory default would be: DeliverUnit.opportunity is required
    return latest_using_app or payment_unit_opportunity or OpportunityFactory(deliver_app=unit.app)


class DeliverUnitFactory(DjangoModelFactory):
    app = SubFactory(CommCareAppFactory)
    slug = Faker("pystr")
    name = Faker("name")
    payment_unit = SubFactory(PaymentUnitFactory)
    opportunity = LazyAttribute(_deliver_unit_opportunity)

    class Meta:
        model = "opportunity.DeliverUnit"


class CompletedWorkFactory(DjangoModelFactory):
    opportunity_access = SubFactory(OpportunityAccessFactory)
    payment_unit = SubFactory(PaymentUnitFactory)
    entity_id = Faker("uuid4")
    entity_name = Faker("name")

    class Meta:
        model = "opportunity.CompletedWork"


class UserVisitFactory(DjangoModelFactory):
    opportunity = SubFactory(OpportunityFactory)
    user = SubFactory("commcare_connect.users.tests.factories.UserFactory")
    opportunity_access = SubFactory(OpportunityAccessFactory)
    deliver_unit = SubFactory(DeliverUnitFactory)
    status = Faker("enum", enum_cls=VisitValidationStatus)
    visit_date = Faker("date_time", tzinfo=UTC)
    date_created = Faker("date_time", tzinfo=UTC)
    form_json = Faker("pydict", value_types=[str, int, float, bool])
    xform_id = Faker("uuid4")
    completed_work = SubFactory(CompletedWorkFactory)

    class Meta:
        model = "opportunity.UserVisit"

    @classmethod
    def _create(cls, model_class, *args, **kwargs):
        # allow overriding auto_now_add
        date_created = kwargs.pop("date_created", None)
        visit = super()._create(model_class, *args, **kwargs)
        if date_created is not None:
            model_class.objects.filter(pk=visit.pk).update(date_created=date_created)
            visit.date_created = date_created
        return visit


class OpportunityClaimFactory(DjangoModelFactory):
    opportunity_access = SubFactory(OpportunityAccessFactory)
    end_date = Faker("date")
    date_claimed = Faker("date")

    class Meta:
        model = "opportunity.OpportunityClaim"


class OpportunityClaimLimitFactory(DjangoModelFactory):
    opportunity_claim = SubFactory(OpportunityClaimFactory)
    payment_unit = SubFactory(PaymentUnitFactory)
    max_visits = Faker("pyint", min_value=1, max_value=100)

    class Meta:
        model = "opportunity.OpportunityClaimLimit"


class CompletedModuleFactory(DjangoModelFactory):
    opportunity = SubFactory(OpportunityFactory)
    user = SubFactory("commcare_connect.users.tests.factories.UserFactory")
    opportunity_access = SubFactory(OpportunityAccessFactory)
    date = Faker("date_time", tzinfo=UTC)
    module = SubFactory(LearnModuleFactory, app=SelfAttribute("..opportunity.learn_app"))
    duration = Faker("time_delta")

    class Meta:
        model = "opportunity.CompletedModule"


class AssessmentFactory(DjangoModelFactory):
    opportunity = SubFactory(OpportunityFactory)
    user = SubFactory("commcare_connect.users.tests.factories.UserFactory")
    opportunity_access = SubFactory(OpportunityAccessFactory)
    app = SubFactory(CommCareAppFactory)
    passed = True
    score = Faker("pyint", min_value=75, max_value=100)
    passing_score = Faker("pyint", min_value=1, max_value=50)
    date = Faker("date_time", tzinfo=UTC)

    class Meta:
        model = "opportunity.Assessment"


class UserInviteFactory(DjangoModelFactory):
    opportunity = SubFactory(OpportunityFactory)
    phone_number = Faker("word")
    message_sid = Faker("word")
    opportunity_access = SubFactory(OpportunityAccessFactory)

    class Meta:
        model = "opportunity.UserInvite"


class DeliverUnitFlagRulesFactory(DjangoModelFactory):
    opportunity = SubFactory(OpportunityFactory)
    deliver_unit = SubFactory(DeliverUnitFactory)

    class Meta:
        model = "opportunity.DeliverUnitFlagRules"


class FormJsonValidationRulesFactory(DjangoModelFactory):
    opportunity = SubFactory(OpportunityFactory)
    name = Faker("word")

    class Meta:
        model = "opportunity.FormJsonValidationRules"


class DeliveryTypeFactory(DjangoModelFactory):
    name = Faker("name")
    description = Faker("text", max_nb_chars=200)

    class Meta:
        model = "opportunity.DeliveryType"


class PaymentFactory(DjangoModelFactory):
    opportunity_access = SubFactory(OpportunityAccessFactory)
    amount = Faker("pydecimal", min_value=1, max_value=10000)
    date_paid = Faker("date_time", tzinfo=UTC)

    class Meta:
        model = "opportunity.Payment"


class PaymentInvoiceFactory(DjangoModelFactory):
    opportunity = SubFactory(OpportunityFactory)
    amount = Faker("pydecimal", min_value=0, max_value=1000)
    date = Faker("date_time", tzinfo=UTC)
    invoice_number = Faker("pystr")

    class Meta:
        model = "opportunity.PaymentInvoice"


class BilledEntityFactory(DjangoModelFactory):
    name = Faker("company")
    address = Faker("address")
    is_active = True
    is_default = False

    class Meta:
        model = "opportunity.BilledEntity"


class InvoiceFinanceRequestFactory(DjangoModelFactory):
    invoice = SubFactory(PaymentInvoiceFactory)
    priority = "expedited"
    note = ""
    contracted_entity = "1"
    gl_account = "66"
    project_name = "Connect Delivery 2026"
    new_vendor = False

    class Meta:
        model = "opportunity.InvoiceFinanceRequest"


class TaskTypeFactory(DjangoModelFactory):
    app = SubFactory(CommCareAppFactory)
    slug = Faker("slug")
    name = Faker("name")
    description = Faker("text")

    class Meta:
        model = "opportunity.TaskType"


class AssignedTaskFactory(DjangoModelFactory):
    task_type = SubFactory(TaskTypeFactory)
    opportunity_access = SubFactory(OpportunityAccessFactory)
    completed_at = Faker("date_time", tzinfo=UTC)
    duration = LazyFunction(lambda: timedelta(hours=1))
    status = AssignedTaskStatus.ASSIGNED
    due_date = LazyFunction(lambda: date.today() + timedelta(days=7))
    assigned_by = SubFactory(UserFactory)

    class Meta:
        model = "opportunity.AssignedTask"


class ExchangeRateFactory(DjangoModelFactory):
    currency_code = "USD"
    rate = 1.0
    rate_date = Faker("date_time", tzinfo=UTC)

    class Meta:
        model = "opportunity.ExchangeRate"


class CompletedWorkInvoiceFactory(DjangoModelFactory):
    invoice = SubFactory(PaymentInvoiceFactory)
    completed_work = SubFactory(
        CompletedWorkFactory,
        opportunity_access__opportunity=SelfAttribute("...invoice.opportunity"),
    )
    month = LazyFunction(lambda: date.today().replace(day=1))
    billed_count = 1
    flw_amount_local = 0
    flw_amount_usd = 0
    org_amount_local = 0
    org_amount_usd = 0
    exchange_rate = SubFactory(ExchangeRateFactory)

    class Meta:
        model = "opportunity.CompletedWorkInvoice"


class CredentialConfigurationFactory(DjangoModelFactory):
    opportunity = SubFactory(OpportunityFactory)

    class Meta:
        model = "opportunity.CredentialConfiguration"


class UserCredentialFactory(DjangoModelFactory):
    user = SubFactory("commcare_connect.users.tests.factories.UserFactory")
    opportunity = SubFactory(OpportunityFactory)
    delivery_type = SubFactory(DeliveryTypeFactory)

    class Meta:
        model = "users.UserCredential"


class BlobMetaFactory(DjangoModelFactory):
    blob_id = Faker("uuid4")
    parent_id = Faker("uuid4")
    content_type = Faker("mime_type")
    content_length = Faker("pyint", min_value=100, max_value=10000)

    class Meta:
        model = "opportunity.BlobMeta"


class AudioAttachmentFactory(DjangoModelFactory):
    user_visit = SubFactory(UserVisitFactory)
    blob_id = Faker("uuid4")
    name = Faker("file_name", extension="m4a")
    content_type = "audio/mp4"
    content_length = Faker("pyint", min_value=100, max_value=10000)

    class Meta:
        model = "opportunity.AudioAttachment"
