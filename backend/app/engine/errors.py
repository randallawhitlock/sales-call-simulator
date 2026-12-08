"""Errors shared by the session service and the reply runner."""


class SessionError(Exception):
    status_code = 400


class ActorUnavailable(SessionError):
    """The customer model didn't answer. The learner's line is saved; retry the same turn."""

    status_code = 502
