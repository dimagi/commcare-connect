import datetime

import pytest
from django.urls import reverse

from commcare_connect.opportunity.tests.factories import OpportunityFactory


@pytest.mark.django_db
@pytest.mark.parametrize("missing", ["learn_app", "deliver_app"])
def test_get_application_skips_missing_apps(missing, client, monkeypatch):
    opportunity = OpportunityFactory(active=True, end_date=datetime.date.today() + datetime.timedelta(days=30))
    other = opportunity.deliver_app if missing == "learn_app" else opportunity.learn_app
    other.cc_domain = "d1"
    other.save()
    setattr(opportunity, missing, None)
    opportunity.save()
    api_key = opportunity.api_key
    monkeypatch.setattr(
        "commcare_connect.commcarehq.views.get_applications_for_user_by_domain",
        lambda key, domain: [{"id": "new", "name": "New"}],
    )
    client.force_login(api_key.user)

    response = client.get(
        reverse("commcarehq:get_applications_by_domain"),
        {"hq_server": api_key.hq_server_id, "api_key": api_key.id, "learn_app_domain": "d1"},
    )

    assert response.status_code == 200
    assert "New" in response.content.decode()
