"""Account operation lifetimes, session changes and provider collection fetches."""

import asyncio

from src.backend import account_session_vault, clients
from src.backend.login_manager import authenticate_account, get_account_video_iterator, provider_is_logged_in
from src.shared.account_capabilities import ACCOUNT_PROVIDERS, account_collection, account_provider_key
from src.shared.account_clients import close_account_client
from src.shared.async_utils import wait_for_completion
from src.shared.errors import LoginError
from src.shared.file_io import run_worker
from src.shared.media import VideoFilters
from src.shared.provider_accounts import (
    SessionExpired,
    account_entries,
    account_lists,
    account_login_failure,
    account_page_failure,
    history_browser,
    verify_account_session,
)
from src.shared.session_vault.mobile import IOSVaultError
from src.shared.transfer_activity import Activity, observe


def account_identity(key):
    if key == "pornhub":
        return getattr(clients.account_client(key).account, "name", "") or ""
    return ""


async def authenticate(backend, key, identity, secret, browser, generation, previous):
    candidate = None
    try:
        candidate = clients.new_account_client(key)
        ok = await authenticate_account(candidate, key, identity, secret, browser)
        if not ok:
            raise LoginError("Sign-in rejected")
        if generation == backend._account_generation[key]:
            previous_client = clients.replace_account_client(key, candidate)
            candidate = None
            backend._spawn(close_account_client(key, previous_client), name=f"close-previous-{key}")
            backend._account_states[key] = {"phase": "connected", "configured": True,
                                         "identity": account_identity(key)}
            if previous["phase"] == "locked":
                backend._account_states[key]["temporary"] = True
            backend._account_jobs.pop(key, None)
            backend._account_lists.pop(key, None)
            backend.accountFetchStateChanged.emit()
    except asyncio.CancelledError:
        raise
    except Exception as error:
        if generation == backend._account_generation[key]:
            reason = account_login_failure(error)
            # A failed replacement leaves an existing working connection intact.
            state = dict(previous, error=reason)
            if previous["phase"] not in ("connected", "locked"):
                if reason == "expired":
                    state.update(phase="expired", configured=True)
                elif reason == "unknown":
                    state.update(phase="unknown")
            backend._account_states[key] = state
    finally:
        if candidate is not None:
            await close_account_client(key, candidate)


async def save_account_session(backend, key, method, secret, generation, previous):
    import json
    record = None
    try:
        payload = account_session_vault.snapshot(clients.account_client(key), key)
        worker = asyncio.create_task(asyncio.to_thread(backend._vault.prepare, key, method, secret, payload))
        try:
            record = await wait_for_completion(worker)
        except asyncio.CancelledError:
            # A native prompt can outlive cancellation. Dispose its new key, never publish it.
            if not worker.cancelled() and worker.exception() is None:
                record = worker.result()
            raise
        if generation == backend._account_generation[key] and not backend._is_shutting_down:
            backend._vault.publish(key, record)
            backend._saved_methods[key] = method
            record = None
            backend._account_states[key] = dict(previous, error="")
    except Exception as error:
        if generation == backend._account_generation[key]:
            issue = error.issue if isinstance(error, IOSVaultError) else "vault_save"
            backend._account_states[key] = dict(previous, error=issue)
    finally:
        if record:
            await run_worker(backend._vault.release, json.loads(record)["header"])


async def unlock_account_session(backend, key, secret, generation):
    candidate = None
    issue = "vault_unlock"
    try:
        rows = await asyncio.to_thread(backend._vault.open, key, secret)
        if generation != backend._account_generation[key]:
            return
        candidate = clients.new_account_client(key)
        issue = "unknown"
        identity = await account_session_vault.restore(candidate, key, rows)
        if generation == backend._account_generation[key] and not backend._is_shutting_down:
            previous = clients.replace_account_client(key, candidate)
            candidate = None
            backend._spawn(close_account_client(key, previous), name=f"close-previous-{key}")
            backend._account_states[key] = {"phase": "connected", "configured": True, "identity": identity}
            return
    except IOSVaultError as error:
        issue = error.issue
    except SessionExpired:
        issue = "expired"
    except Exception:
        pass
    finally:
        if candidate is not None:
            await close_account_client(key, candidate)
    if generation == backend._account_generation[key]:
        backend._account_states[key] = {"phase": "locked", "configured": True, "error": issue}


async def verify_connection(backend, key, generation, previous):
    try:
        identity = await verify_account_session(clients.account_client(key), key)
        # Collection adapters also need the native account handle.
        ready = provider_is_logged_in(key)
        state = {"phase": "connected" if ready else "pending", "needsLogin": not ready,
                 "configured": True, "identity": identity}
    except SessionExpired:
        state = {"phase": "expired", "configured": True}
    except Exception:
        state = dict(previous, phase="unknown", error="unknown")
    if generation == backend._account_generation[key]:
        if previous.get("temporary"):
            state["temporary"] = True
        backend._account_states[key] = state


def begin_account_operation(backend, key, phase, run):
    if (key not in ACCOUNT_PROVIDERS or key in backend._account_tasks or backend._is_shutting_down
            or (phase != "removing" and backend._active_account_source and backend._active_account_source[0] == key)):
        return
    previous = backend._connection(key)
    generation = backend._account_generation.get(key, 0) + 1
    backend._account_generation[key] = generation
    backend._account_states[key] = dict(previous, phase=phase, error="")
    if (live := getattr(backend, "live_status", None)) and phase in {"authenticating", "checking", "unlocking"}:
        activity = Activity()
        with observe(activity):
            task = backend._spawn(run(generation, previous), name=f"{phase}-{key}")
        live.watch_login(task, key, phase, activity)
    else:
        task = backend._spawn(run(generation, previous), name=f"{phase}-{key}")
    backend._account_tasks[key] = (task, previous)
    backend._login_task = task

    def finished(done):
        if key in backend._account_tasks and backend._account_tasks[key][0] is done:
            del backend._account_tasks[key]
            if done.cancelled():
                backend._account_states[key] = previous
            backend.accountStateChanged.emit()
            backend.loginStateChanged.emit()
    task.add_done_callback(finished)
    backend.accountStateChanged.emit()
    backend.loginStateChanged.emit()


def fetch_account_videos(
    backend,
    provider: str,
    collection: str,
    playlist_url: str = "",
) -> None:
    key = account_provider_key(provider)
    if key not in ACCOUNT_PROVIDERS or backend.busy or backend._is_shutting_down or key in backend._account_tasks:
        return
    source = account_collection(key, collection)
    if source is None:
        return
    collection = source.key
    if backend._connection(key)["phase"] != "connected":
        return
    if (
        source.requires_local_input
        and not playlist_url.strip()
        and not history_browser(clients.existing_account_client(key))
    ):
        backend._account_jobs.setdefault(key, {})[collection] = {"phase": "input_required"}
        backend.accountFetchStateChanged.emit()
        return
    browse = source.choose_list and not playlist_url
    backend._active_account_source = (key, collection)
    backend._account_jobs.setdefault(key, {})[collection] = {"phase": "loading"}
    backend._account_fetch_in_progress = True
    backend._account_fetch_task = backend._start_video_fetch(
        backend._run_fetch_account_videos(key, collection, playlist_url),
        name=f"browse-account-{collection}" if browse else f"account-{key}-{collection}",
    )
    backend.accountFetchStateChanged.emit()


async def run_fetch_account_videos(backend, provider, collection, playlist_url=""):
    key = account_provider_key(provider)
    generation = backend._account_generation.get(key, 0)
    phase = "failed"
    try:
        selected = {}
        source = account_collection(key, collection)
        if source and source.choose_list:
            if not playlist_url:
                items = await account_lists(key, clients.account_client(key).account, collection)
                if generation == backend._account_generation.get(key, 0):
                    backend._account_lists.setdefault(key, {})[collection] = items
                phase = "listed" if items else "empty"
                return
            items = backend._account_lists.get(key, {}).get(collection, ())
            if not playlist_url.isdecimal() or int(playlist_url) >= len(items):
                raise LoginError("Choose an entry from this account list.")
            selected["container"] = items[int(playlist_url)]
        iterator, source_name = get_account_video_iterator(
            provider=provider, collection=collection, playlist_url=playlist_url, **selected,
        )
        await backend.process_videos(iterator=account_entries(iterator), custom_options="", filters=VideoFilters(),
                                     origin_iterator_name=source_name, propagate_stream_errors=True)
        phase = "partial" if backend._preparation_had_errors else "complete"
    except asyncio.CancelledError:
        phase = "cancelled"
        raise
    except LoginError:
        phase = "invalid" if collection == "playlist" else "failed"
    except Exception as error:
        phase = account_page_failure(error)
        if phase == "expired" and generation == backend._account_generation.get(key, 0):
            backend._account_states[key] = {"phase": "expired", "configured": True,
                                         "temporary": backend._connection(key).get("temporary", False)}
            backend.accountStateChanged.emit()
        backend.logger.warning("Account list %s/%s: %s", key, collection, phase)
    finally:
        if generation == backend._account_generation.get(key, 0):
            backend._account_jobs.setdefault(key, {})[collection] = {
                "phase": "cancelled" if backend._fetch_stop.is_set() else phase, "count": backend._prepared_items}
        backend._account_fetch_in_progress = False
        backend.accountFetchStateChanged.emit()


def drop_account_client(backend, key):
    if key not in ACCOUNT_PROVIDERS:
        return
    backend._account_generation[key] = backend._account_generation.get(key, 0) + 1
    operation = backend._account_tasks.pop(key, None)
    if operation is not None:
        operation[0].cancel()
    if backend._active_account_source and backend._active_account_source[0] == key:
        backend.cancel_fetching()
    old = clients.replace_account_client(key, clients.new_account_client(key))
    backend._spawn(close_account_client(key, old), name=f"disconnect-{key}")
    backend._account_states.pop(key, None)
    backend._account_jobs.pop(key, None)
    backend._account_lists.pop(key, None)
    backend.accountStateChanged.emit()
    backend.accountFetchStateChanged.emit()
    backend.loginStateChanged.emit()


def cancel_account_operation(backend, key):
    operation = backend._account_tasks.get(key)
    if operation is not None and not operation[0].done() and backend._connection(key)["phase"] != "removing":
        task, previous = backend._account_tasks.pop(key)
        backend._account_generation[key] += 1
        task.cancel()
        backend._account_states[key] = previous
        backend.accountStateChanged.emit()
        backend.loginStateChanged.emit()


async def remove_saved_session(backend, key):
    try:
        await run_worker(backend._vault.forget, key)
    except Exception:
        backend._account_states[key] = {"phase": "locked", "configured": True, "error": "vault_remove"}
    else:
        backend._saved_methods.pop(key, None)
        backend._account_states.pop(key, None)


def disconnect_account(backend, key):
    if key not in ACCOUNT_PROVIDERS or backend._is_shutting_down:
        return
    if backend._saved_methods.get(key) in {"biometric", "pin", "tpm", "unavailable"}:
        if backend._connection(key)["phase"] != "removing":
            backend._drop_account_client(key)
            backend._begin_account_operation(key, "removing", lambda *_: remove_saved_session(backend, key))
        return
    try:
        backend._vault.forget(key)
    except OSError:
        backend._account_states[key] = dict(backend._connection(key), error="vault_remove")
        backend.accountStateChanged.emit()
        return
    backend._saved_methods.pop(key, None)
    backend._drop_account_client(key)
