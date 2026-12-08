from django.utils.translation import gettext

# How many blocked areas the error message names; the response lists all of them.
MAX_BLOCKED_SLUGS_IN_MESSAGE = 10


class ImportRejected(Exception):
    """Raised inside run()'s transaction to undo everything saved so far."""


class WorkAreasNotReassignable(Exception):
    """Some of the work areas in an assignment request are excluded or inaccessible.

    Raised before anything is saved, so the whole request is refused.
    """

    def __init__(self, work_areas):
        self.work_areas = list(work_areas)
        super().__init__(f"Work areas can't be assigned: {[wa.id for wa in self.work_areas]}")

    def response_data(self):
        """The 400 response body both the map and the API return. The map shows the error as is."""
        slugs = ", ".join(wa.slug for wa in self.work_areas[:MAX_BLOCKED_SLUGS_IN_MESSAGE])
        if len(self.work_areas) > MAX_BLOCKED_SLUGS_IN_MESSAGE:
            slugs += ", …"
        return {
            "error": gettext("Excluded or inaccessible work areas can't be assigned: %(slugs)s") % {"slugs": slugs},
            "blocked_work_areas": [{"id": wa.id, "slug": wa.slug, "status": wa.status} for wa in self.work_areas],
        }
