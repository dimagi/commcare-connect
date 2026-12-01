import datetime

import pytest

from commcare_connect.commcarehq.views import app_ids_in_use


@pytest.mark.django_db
@pytest.mark.parametrize("missing, kept", [("learn_app", "deliver_app"), ("deliver_app", "learn_app")])
def test_app_ids_in_use_skips_missing_apps(missing, kept, opportunity):
    opportunity.active = True
    opportunity.end_date = datetime.date.today() + datetime.timedelta(days=30)
    kept_app = getattr(opportunity, kept)
    kept_app.cc_domain = "d1"
    kept_app.save()
    setattr(opportunity, missing, None)
    opportunity.save()

    assert app_ids_in_use("d1") == {kept_app.cc_app_id}
