"""Database-specific exceptions."""


class PocketBaseError(RuntimeError):
    """Raised when the embedded PocketBase service or API request fails."""


class PocketBaseStartupError(PocketBaseError):
    """Initialization failed and the tracker has already notified its listener."""
