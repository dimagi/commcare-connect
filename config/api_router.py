from django.conf import settings
from django.urls import include, path
from rest_framework.routers import DefaultRouter, SimpleRouter

from commcare_connect.flags.api.views import FlagListView, FlagToggleView
from commcare_connect.form_receiver.views import FormReceiver
from commcare_connect.opportunity.api.views.automation import (
    InviteUsersView,
    OpportunityActivateView,
    PaymentUnitCreateView,
    WorkerMessageView,
    WorkerSuspendView,
    WorkerUnsuspendView,
)
from commcare_connect.opportunity.api.views.mobile import (
    ClaimOpportunityView,
    ConfirmPaymentsView,
    ConfirmPaymentView,
    DeliveryProgressView,
    OpportunityViewSet,
    UserLearnProgressView,
    UserVisitViewSet,
)
from commcare_connect.opportunity.api.views.task_completion import TaskCompletedView
from commcare_connect.program.api.views import (
    ProgramApplicationAcceptView,
    ProgramApplicationCreateView,
    ProgramCreateView,
    ProgramOpportunityCreateView,
)
from commcare_connect.users.api.views import UserViewSet

if settings.DEBUG:
    router = DefaultRouter()
else:
    router = SimpleRouter()

router.register("users", UserViewSet)
router.register("opportunity", OpportunityViewSet, basename="Opportunity")
router.register("opportunity/(?P<opportunity_id>.+)/user_visit", UserVisitViewSet, basename="UserVisit")

app_name = "api"
urlpatterns = [
    path("", include(router.urls)),
    path("receiver/", FormReceiver.as_view(), name="receiver"),
    path("task_completed/", TaskCompletedView.as_view(), name="task_completed"),
    path("opportunity/<slug:pk>/learn_progress", UserLearnProgressView.as_view(), name="learn_progress"),
    path("opportunity/<slug:pk>/claim", ClaimOpportunityView.as_view()),
    path("opportunity/<slug:pk>/delivery_progress", DeliveryProgressView.as_view(), name="deliver_progress"),
    path("payment/<slug:pk>/confirm", ConfirmPaymentView.as_view(), name="confirm_payment"),
    path("payment/confirm", ConfirmPaymentsView.as_view(), name="confirm_payments"),
    # Automation API (programs, program opportunities, payment units, user invites)
    path("programs/", ProgramCreateView.as_view(), name="program_create"),
    path(
        "programs/<uuid:program_id>/applications/",
        ProgramApplicationCreateView.as_view(),
        name="program_application_create",
    ),
    path(
        "programs/<uuid:program_id>/applications/<uuid:application_id>/accept/",
        ProgramApplicationAcceptView.as_view(),
        name="program_application_accept",
    ),
    path(
        "programs/<uuid:program_id>/opportunities/",
        ProgramOpportunityCreateView.as_view(),
        name="program_opportunity_create",
    ),
    path(
        "opportunities/<uuid:opportunity_id>/payment_units/",
        PaymentUnitCreateView.as_view(),
        name="payment_unit_create",
    ),
    path(
        "opportunities/<uuid:opportunity_id>/activate/",
        OpportunityActivateView.as_view(),
        name="opportunity_activate",
    ),
    path(
        "opportunities/<uuid:opportunity_id>/invite_users/",
        InviteUsersView.as_view(),
        name="invite_users",
    ),
    path(
        "opportunities/<uuid:opportunity_id>/workers/suspend/",
        WorkerSuspendView.as_view(),
        name="workers_suspend",
    ),
    path(
        "opportunities/<uuid:opportunity_id>/workers/unsuspend/",
        WorkerUnsuspendView.as_view(),
        name="workers_unsuspend",
    ),
    path(
        "opportunities/<uuid:opportunity_id>/workers/message/",
        WorkerMessageView.as_view(),
        name="workers_message",
    ),
    # Feature flags: list what the caller may toggle, and turn a flag on or off for one opportunity
    path("flags/", FlagListView.as_view(), name="flag_list"),
    path(
        "flags/<str:flag_name>/opportunities/<uuid:opportunity_id>/",
        FlagToggleView.as_view(),
        name="flag_toggle",
    ),
]
