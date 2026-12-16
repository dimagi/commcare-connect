from django.db import connection
from django.test.utils import CaptureQueriesContext

from commcare_connect.users.helpers import CURRENT_ORG_SESSION_KEY


def work_in(client, organization):
    """Makes ``organization`` the user's current one, as opening one of its pages does."""
    session = client.session
    session[CURRENT_ORG_SESSION_KEY] = organization.slug
    session.save()


def count_queries(client, url):
    """The number of database queries a GET of ``url`` runs."""
    with CaptureQueriesContext(connection) as queries:
        client.get(url)
    return len(queries)
