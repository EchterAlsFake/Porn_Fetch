"""Common TUF feed availability policy for CLI and Android clients."""
from tuf.api.exceptions import DownloadError, DownloadHTTPError, DownloadLengthMismatchError

from .service_transport import NETWORK_ERRORS
from .tor_runtime import TorUnavailable
from .update_channels import UpdateUnavailable


def lookup_target(client, name: str, feed: str):
    """Allow a missing Beta feed. Never downgrade verification or route failures."""
    try:
        target = client.get_targetinfo(name)
    except DownloadHTTPError as error:
        if error.status_code == 404 and feed == "beta":
            return None
        if error.status_code < 400:
            raise
        raise UpdateUnavailable(f"{feed} update repository returned HTTP {error.status_code}") from error
    except DownloadLengthMismatchError as error:
        raise ValueError("Invalid update metadata length") from error
    except TorUnavailable:
        raise
    except (DownloadError, *NETWORK_ERRORS) as error:
        raise UpdateUnavailable(f"Could not reach the {feed} update repository") from error
    if target is None and feed == "stable":
        raise UpdateUnavailable("No stable update repository for this platform")
    return target
