class ListTooLongError(Exception):
    """Raised when a list exceeds the maximum allowed size for a bulk operation."""


class TaskAlreadyAssignedError(Exception):
    """Raised when a task type is already assigned (and not yet completed) for an opportunity access."""


class WorkersNotFound(Exception):
    """Some usernames don't name a worker the action applies to, so the action changed nothing.

    `usernames` lists them in the order they were given.
    """

    def __init__(self, usernames: list[str], message: str):
        super().__init__(message)
        self.usernames = usernames
        self.message = message
