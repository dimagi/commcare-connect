import pytest

from commcare_connect.data_export.tests.helpers import add_export_credentials, add_v2_header


@pytest.fixture
def v2_export_client(api_client, org_user_member):
    add_export_credentials(api_client, org_user_member)
    add_v2_header(api_client)
    return api_client
