import uuid

import pytest

from commcare_connect.commcarehq.serializers import ApplicationOptionsQuerySerializer, DomainOptionsQuerySerializer

KEY_PARAMS = {"hq_server": "1", "api_key": "2"}


@pytest.mark.parametrize(
    "params",
    [
        {},
        {"hq_server": "1"},
        {"api_key": "2"},
        {"hq_server": "abc", "api_key": "2"},
        {"hq_server": "1", "api_key": "x"},
    ],
)
def test_domain_options_query_needs_numeric_server_and_key(params):
    assert not DomainOptionsQuerySerializer(data=params).is_valid()


def test_domain_options_query_cleans_ids_to_ints():
    query = DomainOptionsQuerySerializer(data=KEY_PARAMS)
    assert query.is_valid()
    assert (query.validated_data["hq_server"], query.validated_data["api_key"]) == (1, 2)


@pytest.mark.parametrize("domain_param", ["learn_app_domain", "deliver_app_domain"])
def test_application_options_query_takes_either_domain(domain_param):
    query = ApplicationOptionsQuerySerializer(data={**KEY_PARAMS, domain_param: "dom"})
    assert query.is_valid()
    assert query.validated_data["domain"] == "dom"
    assert query.validated_data["opportunity"] is None


def test_application_options_query_needs_a_domain():
    assert not ApplicationOptionsQuerySerializer(data={**KEY_PARAMS, "learn_app_domain": ""}).is_valid()


def test_application_options_query_cleans_the_opportunity_to_a_uuid():
    opportunity_id = uuid.uuid4()
    query = ApplicationOptionsQuerySerializer(
        data={**KEY_PARAMS, "learn_app_domain": "dom", "opportunity": str(opportunity_id)}
    )
    assert query.is_valid()
    assert query.validated_data["opportunity"] == opportunity_id


def test_application_options_query_refuses_a_malformed_opportunity():
    query = ApplicationOptionsQuerySerializer(data={**KEY_PARAMS, "learn_app_domain": "dom", "opportunity": "nope"})
    assert not query.is_valid()
