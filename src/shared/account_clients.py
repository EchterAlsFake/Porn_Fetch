"""Dispose of isolated account clients without changing the outcome of sign-in."""
import logging
from collections.abc import MutableMapping
from contextlib import contextmanager

from .account_capabilities import COOKIE_ACCOUNT_PROVIDERS
from .provider_clients import ProviderCleanup

logger = logging.getLogger(__name__)


@contextmanager
def _cleanup_step(action):
    """Continue revocation even when one provider object is already unusable."""
    try:
        yield
    except Exception as error:
        logger.warning("Could not %s (%s)", action, type(error).__name__)


def clear_provider_session(account):
    with _cleanup_step("clear provider session"):
        account.clear_session()


def _clear_transport(core):
    if core is None:
        return
    with _cleanup_step("clear session cookies"):
        if (session := getattr(core, "session", None)) is not None:
            session.cookies.clear()
    with _cleanup_step("clear session headers"):
        headers = getattr(getattr(core, "session", None), "headers", None)
        if isinstance(headers, MutableMapping):
            for name in list(headers):
                if name.casefold() in {"authorization", "cookie"}:
                    del headers[name]
    with _cleanup_step("clear account configuration"):
        if getattr(core, "account_only", False) and getattr(core, "configuration", None) is not None:
            core.configuration.cookies = None
    with _cleanup_step("reset account cache"):
        reset = getattr(core, "reset_identity", None)
        if reset:
            reset()


def clear_account_session(provider, client):
    """Revoke local credentials immediately, even for references held by old rows."""
    account = None
    with _cleanup_step("read provider account"):
        account = getattr(client, "account", None)
    if provider in COOKIE_ACCOUNT_PROVIDERS and account is not None:
        clear_provider_session(account)
    if provider == "xvideos" and account is not None:
        with _cleanup_step("clear account tokens"):
            if getattr(account, "cookies", None):
                account.cookies.clear()
    with _cleanup_step("detach provider account"):
        if provider == "pornhub":
            client.logged = False
        elif account is not None:
            client.account = None
    with _cleanup_step("clear account credentials"):
        if getattr(client, "credentials", None):
            client.credentials.clear()
    with _cleanup_step("revoke account transport"):
        _clear_transport(client.core)
        # A fallback resolver uses a separate copy of the signed-in session.
        _clear_transport(getattr(client.core, "_dns_fallback_core", None))


def close_account_client(provider, client):
    """Revoke synchronously, then join the same cleanup used at pool shutdown."""
    clear_account_session(provider, client)
    cleanup = ProviderCleanup(logger)
    with _cleanup_step("retire account client"):
        cleanup.add(client.core)
        cleanup.schedule()
    return cleanup.drain()
