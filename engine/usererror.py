"""UserError: a problem the user can fix themselves (a program to install, a support or load to add, a face to
pick again, a bad name). The engine shows its message as a plain notice and never offers an error report for it:
no traceback in the log, no error count for the window (ui/js/report.js), HTTP 400 instead of 500.
Anything else that goes wrong is still treated as a GromaCAD bug and reported."""


class UserError(RuntimeError):
    pass


def is_user_error(e):
    return isinstance(e, UserError)


class BadInput(UserError, ValueError):
    """A bad name, a missing file, a document that doesn't exist: a UserError that `except ValueError` also catches."""
