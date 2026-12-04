from django.urls import path

from commcare_connect.users import views
from commcare_connect.users.views import (
    AcceptInviteView,
    CheckInvitedUserView,
    InviteRedirectView,
    ResendInvitesView,
    RetrieveUserOTPView,
    SelectOrganizationView,
    SMSStatusCallbackView,
    UpdateUserProfileView,
    UserToggleView,
    create_user_link_view,
    demo_user_tokens,
    start_learn_app,
    user_redirect_view,
    user_update_view,
)

app_name = "users"
urlpatterns = [
    path("redirect/", view=user_redirect_view, name="redirect"),
    path("select_organization/", view=SelectOrganizationView.as_view(), name="select_organization"),
    path("update/", view=user_update_view, name="update"),
    path("create_user_link/", view=create_user_link_view, name="create_user_link"),
    path("start_learn_app/", view=start_learn_app, name="start_learn_app"),
    path("accept_invite/<slug:invite_id>/", view=AcceptInviteView.as_view(), name="accept_invite"),
    path("invite_redirect/<uuid:opportunity_uuid>/", view=InviteRedirectView.as_view(), name="invite_redirect"),
    path("demo_users/", view=demo_user_tokens, name="demo_users"),
    path("sms_status_callback/", SMSStatusCallbackView.as_view(), name="sms_status_callback"),
    path("api_keys/", views.get_api_keys, name="get_api_keys"),
    path("invited_user/", CheckInvitedUserView.as_view(), name="check_invited_user"),
    path("resend_invites/", ResendInvitesView.as_view(), name="resend_invites"),
    path("update_profile/", UpdateUserProfileView.as_view(), name="update_profile"),
    path("connect_user_otp/", RetrieveUserOTPView.as_view(), name="connect_user_otp"),
    path("toggles/", UserToggleView.as_view(), name="user_toggle_view"),
    path("internal_features/", views.internal_features, name="internal_features"),
    path("internal_features/primary_sectors/", views.PrimarySectorListView.as_view(), name="primary_sector_list"),
    path(
        "internal_features/primary_sectors/add/",
        views.PrimarySectorCreateView.as_view(),
        name="primary_sector_create",
    ),
    path(
        "internal_features/primary_sectors/<int:pk>/edit/",
        views.PrimarySectorUpdateView.as_view(),
        name="primary_sector_update",
    ),
    path(
        "internal_features/primary_sectors/<int:pk>/delete/",
        views.PrimarySectorDeleteView.as_view(),
        name="primary_sector_delete",
    ),
    path("internal_features/delivery_types/", views.DeliveryTypeListView.as_view(), name="delivery_type_list"),
    path(
        "internal_features/delivery_types/add/",
        views.DeliveryTypeCreateView.as_view(),
        name="delivery_type_create",
    ),
    path(
        "internal_features/delivery_types/<int:pk>/edit/",
        views.DeliveryTypeUpdateView.as_view(),
        name="delivery_type_update",
    ),
    path(
        "internal_features/delivery_types/<int:pk>/delete/",
        views.DeliveryTypeDeleteView.as_view(),
        name="delivery_type_delete",
    ),
    path("internal_features/billed_entities/", views.BilledEntityListView.as_view(), name="billed_entity_list"),
    path(
        "internal_features/billed_entities/add/",
        views.BilledEntityCreateView.as_view(),
        name="billed_entity_create",
    ),
    path(
        "internal_features/billed_entities/<int:pk>/edit/",
        views.BilledEntityUpdateView.as_view(),
        name="billed_entity_update",
    ),
    path(
        "internal_features/billed_entities/<int:pk>/delete/",
        views.BilledEntityDeleteView.as_view(),
        name="billed_entity_delete",
    ),
    path(
        "internal_features/billed_entities/<int:pk>/make_default/",
        views.BilledEntityMakeDefaultView.as_view(),
        name="billed_entity_make_default",
    ),
    path("permission_management/", view=views.permission_management, name="permission_management"),
    path(
        "permission_management_search/", view=views.permission_management_search, name="permission_management_search"
    ),
    path(
        "permission_management_update/", view=views.permission_management_update, name="permission_management_update"
    ),
]
