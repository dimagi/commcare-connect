import pytest
from django.contrib.auth.models import Permission

from commcare_connect.users.models import User
from commcare_connect.users.tests.factories import UserFactory


def _user_with_permission(codename):
    user = UserFactory()
    user.user_permissions.add(Permission.objects.get(codename=codename))
    # Re-fetch so the permission cache doesn't hide the new permission.
    return User.objects.get(pk=user.pk)


@pytest.fixture
def staff_user(db):
    """Has internal feature access: may toggle any flag."""
    return _user_with_permission("product_features_access")


@pytest.fixture
def all_org_access_user(db):
    return _user_with_permission("all_org_access")
