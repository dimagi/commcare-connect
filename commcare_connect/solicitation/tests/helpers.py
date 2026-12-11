from django.db import connection
from django.test.utils import CaptureQueriesContext


def count_queries(client, url):
    """The number of database queries a GET of ``url`` runs."""
    with CaptureQueriesContext(connection) as queries:
        client.get(url)
    return len(queries)
