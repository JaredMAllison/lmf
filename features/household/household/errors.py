"""Error types the CLI catches, kept free of third-party imports.

The calendar modules need python3-icalendar and dateutil; the money commands (Plan 1) must
run without them. So these classes live here, and `__main__` and `bulletin` import the
calendar modules only inside the calendar code paths."""


class EventError(Exception):
    pass


class CalSyncError(Exception):
    pass


class MassVanishError(CalSyncError):
    """Many events vanished from the calendar folder at once; --force lifts this guard."""
