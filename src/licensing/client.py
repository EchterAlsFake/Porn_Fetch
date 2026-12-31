"""Keygen CE client using Porn Fetch's shared asynchronous BaseCore transport."""
from __future__ import annotations

import asyncio
import json
import secrets
import time
import uuid
from copy import copy
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Protocol

from base_api.modules.errors import AccessDeniedError, HTTPStatusError
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
from curl_cffi.requests.exceptions import (
    ConnectionError as CurlConnectionError,
)
from curl_cffi.requests.exceptions import (
    RequestException,
    SSLError,
)
from curl_cffi.requests.exceptions import (
    Timeout as CurlTimeout,
)

from src.shared.errors import SNILeak
from src.shared.tor_runtime import ONION_CONNECT_TIMEOUT
from src.shared.version import RELEASE_TIMESTAMP

from .config import LICENSE_ORIGIN, account_endpoint
from .crypto import (
    BETA_ACCOUNT as BETA_ACCOUNT,
)
from .crypto import (
    BETA_MESSAGE,
    EMERGENCY_URL,
    WEEK,
    BetaLicenseError,
    LicenseError,
    decode,
    timestamp,
    verify_emergency_permit,
    verify_license_key,
)
from .crypto import (
    BETA_POLICY as BETA_POLICY,
)
from .state import license_state

DAY = 86400
INITIAL_GRACE = 3 * DAY
MAX_LICENSE_BYTES = 32 * 1024
OUTAGES = frozenset({"network_unavailable", "server_unavailable"})


class AsyncRequestCore(Protocol):
    async def request(self, url: str, **kwargs: Any) -> Any: ...


class TemporaryFailure(Exception):
    def __init__(self, state: str = "network_unavailable"):
        self.state = state


class FuturePermitError(LicenseError):
    """A correctly signed permit is dated ahead of the local clock."""


class LicenseTooLarge(LicenseError):
    """The selected document exceeds the license import limit."""


def license_bytes(blob: str | bytes) -> bytes:
    """Enforce the byte limit before trimming any surrounding clipboard whitespace."""
    if len(blob) > MAX_LICENSE_BYTES:
        raise LicenseTooLarge("License files may not exceed 32 KiB")
    try:
        raw = blob.encode("utf-8") if isinstance(blob, str) else blob
    except UnicodeError:
        raise LicenseError("Invalid license text") from None
    if len(raw) > MAX_LICENSE_BYTES:
        raise LicenseTooLarge("License files may not exceed 32 KiB")
    return raw


class _GuestUnverified(Exception):
    """Abort the transaction so a failed guest check cannot change offline access."""


class Rejected(Exception):
    def __init__(self, state: str):
        self.state = state


def _machine_missing(body: dict) -> bool:
    """Only a single, consistent API error can resolve a lost DELETE response."""
    errors = body.get("errors")
    if body.get("data") is not None or not isinstance(errors, list) or len(errors) != 1:
        return False
    error = errors[0]
    if not isinstance(error, dict) or str(error.get("status", 404)) != "404":
        return False
    if "code" in error:
        return error["code"] in ("NOT_FOUND", "MACHINE_NOT_FOUND")
    return "status" in error and error.get("title") in ("Not Found", "Machine Not Found")


@dataclass(frozen=True)
class LicenseStatus:
    state: str
    allowed: bool
    expires_at: float | None = None
    license_expires_at: float | None = None
    next_check_at: float | None = None
    server_rejected: bool = False
    failure: str | None = None

    @property
    def can_check_as_guest(self) -> bool:
        return (not self.server_rejected and (self.failure or self.state) in OUTAGES
                and self.state in OUTAGES | {"offline_grace", "expired_grace",
                                             "initial_offline_grace", "initial_grace_expired"})

    def entitled_to(self, release_timestamp: float) -> bool:
        """Verified permanent entitlement has no release-date cutoff."""
        return self.allowed


class LicenseClient:
    """Persist and validate schema-2 licenses without owning a network session."""

    def __init__(
        self,
        state_dir: str | Path,
        *,
        core: AsyncRequestCore,
        public_key: str,
        account_id: str,
        product_id: str,
        policy_id: str,
        base_url: str = LICENSE_ORIGIN,
        emergency_public_key: str | None = None,
        clock: Callable[[], float] = time.time,
        monotonic: Callable[[], float] = time.monotonic,
        release_timestamp: float = RELEASE_TIMESTAMP,
    ) -> None:
        self.base_url = account_endpoint(base_url, account_id)
        try:
            self.public_key = Ed25519PublicKey.from_public_bytes(bytes.fromhex(public_key))
        except (TypeError, ValueError):
            raise LicenseError("The bundled licensing public key is invalid") from None
        try:
            self.emergency_public_key = (
                Ed25519PublicKey.from_public_bytes(bytes.fromhex(emergency_public_key))
                if emergency_public_key else None
            )
        except (ValueError, TypeError):
            raise LicenseError("The bundled emergency public key is invalid") from None
        self.account_id = account_id
        self.product_id = product_id
        self.policy_id = policy_id
        self.core = core
        self.release_timestamp = release_timestamp
        self.clock = clock
        self.monotonic = monotonic
        self.anchor_wall = clock()
        self.anchor_mono = monotonic()
        self.directory = Path(state_dir)
        self.path = self.directory / "licensing.sqlite3"
        self._closed = False
        self._startup_pending = True
        self._checked_identity: tuple[str, str] | None = None

    def _state(self):
        return license_state(self.path)

    async def close(self) -> None:
        """Release this logical client; the application owns and closes BaseCore."""
        self._closed = True

    def verify_key(self, key: str) -> dict[str, Any]:
        return verify_license_key(key, self.public_key, account_id=self.account_id,
                                  product_id=self.product_id, policy_id=self.policy_id)

    def verify_permit(
        self,
        certificate: str,
        *,
        license_id: str,
        installation_id: str,
        now: float,
    ) -> dict[str, Any]:
        try:
            if not isinstance(certificate, str) or len(certificate) > 65536:
                raise ValueError
            prefix = "-----BEGIN MACHINE FILE-----\n"
            suffix = "-----END MACHINE FILE-----\n"
            if not certificate.startswith(prefix) or not certificate.endswith(suffix):
                raise ValueError
            encoded = "".join(certificate[len(prefix):-len(suffix)].split())
            document = json.loads(decode(encoded))
            if document["alg"] != "base64+ed25519":
                raise ValueError
            self.public_key.verify(
                decode(document["sig"]),
                ("machine/" + document["enc"]).encode("ascii"),
            )
            payload = json.loads(decode(document["enc"]))
            meta = payload["meta"]
            machine = payload["data"]
            issued = timestamp(meta["issued"])
            expiry = timestamp(meta["expiry"])
            if type(meta["ttl"]) is not int or not 0 < meta["ttl"] <= WEEK:
                raise ValueError
            if abs(expiry - issued - meta["ttl"]) > 1:
                raise ValueError
            if issued > now + 300:
                raise FuturePermitError("The license server and this device disagree on the current time")
            relationships = machine["relationships"]
            if (
                machine["type"] != "machines"
                or relationships["account"]["data"]["id"] != self.account_id
                or relationships["product"]["data"]["id"] != self.product_id
                or relationships["license"]["data"]["id"] != license_id
                or machine["attributes"]["fingerprint"] != installation_id
            ):
                raise ValueError
            licenses = [
                item for item in payload["included"]
                if item["type"] == "licenses" and item["id"] == license_id
            ]
            if len(licenses) != 1:
                raise ValueError
            attributes = licenses[0]["attributes"]
            if attributes["suspended"] is not False:
                raise ValueError
            # License permanence does not change the bounded meta.expiry/ttl above.
            # Index the claim so a missing expiry cannot be mistaken for null.
            if attributes["expiry"] is not None:
                raise ValueError
            if licenses[0]["relationships"]["policy"]["data"]["id"] != self.policy_id:
                raise ValueError
            return {
                "issued": issued,
                "expiry": expiry,
                "machine_id": machine["id"],
                "license_expiry": attributes["expiry"],
            }
        except FuturePermitError:
            raise
        except (ValueError, KeyError, TypeError, AttributeError, RecursionError, InvalidSignature):
            raise LicenseError("Machine permit signature or signed claims are invalid") from None

    async def _request(
        self,
        method: str,
        path: str,
        key: str,
        *,
        json_data: dict[str, Any] | None = None,
        releasing: bool = False,
    ) -> dict[str, Any]:
        # Validation is safe to repeat. Machine creation and checkout are never retried here.
        attempts = 2 if method == "GET" or path == "licenses/actions/validate-key" else 1
        for attempt in range(attempts):
            try:
                via_tor = getattr(self.core, "tor_enabled", False) is True
                if via_tor:
                    await self.core.prepare()
                async with asyncio.timeout(150 if via_tor else 25):
                    response = await self.core.request(
                        url=self.base_url + path, method=method,
                        headers={"Authorization": "License " + key,
                                 "Accept": "application/vnd.api+json",
                                 "Content-Type": "application/vnd.api+json",
                                 "User-Agent": "PornFetch-license-client"},
                        json_data=json_data, allow_redirects=False,
                        timeout=(ONION_CONNECT_TIMEOUT if via_tor else 5, 20), retry_non_idempotent=False,
                    )
                status = response.status_code
                if method == "DELETE" and status == 204:
                    return {}
                if method == "DELETE" and 200 <= status < 300:
                    raise TemporaryFailure("malformed_response")
                if status in (408, 425, 429) or status >= 500:
                    raise TemporaryFailure("server_unavailable")
                try:
                    body = response.json()
                    if not isinstance(body, dict):
                        raise ValueError
                except (ValueError, TypeError, AttributeError, RecursionError):
                    if releasing and status == 404:
                        raise TemporaryFailure("malformed_response") from None
                    if status in (401, 403):
                        raise Rejected("suspended_or_denied" if status == 403 else "rejected") from None
                    if status == 404:
                        raise Rejected("not_found") from None
                    if not 200 <= status < 300:
                        raise Rejected("activation_failed" if path == "machines" else "rejected") from None
                    raise TemporaryFailure("malformed_response") from None
                if not 200 <= status < 300:
                    if releasing and status == 404 and not _machine_missing(body):
                        raise TemporaryFailure("malformed_response")
                    errors = body.get("errors", [])
                    errors = [item for item in errors if isinstance(item, dict)] if isinstance(errors, list) else []
                    codes = {item["code"] for item in errors if isinstance(item.get("code"), str)}
                    if codes & {"MACHINE_LIMIT_EXCEEDED", "MACHINE_LIMIT_EXCEEDED_FOR_LICENSE", "TOO_MANY_MACHINES"}:
                        raise Rejected("installation_limit")
                    if codes & {"LICENSE_SUSPENDED"}:
                        raise Rejected("suspended")
                    if status == 403:
                        raise Rejected("suspended_or_denied")
                    if codes & {"FINGERPRINT_TAKEN"} and path == "machines":
                        raise Rejected("machine_conflict")
                    if status == 404:
                        raise Rejected("not_found")
                    raise Rejected("activation_failed" if path == "machines" else "rejected")
                return body
            except Rejected:
                raise
            except AccessDeniedError:
                raise Rejected("rejected") from None
            except HTTPStatusError as error:
                if error.status_code == 404 and releasing:
                    raise TemporaryFailure("malformed_response") from None
                if error.status_code == 404:
                    raise Rejected("not_found") from None
                if error.status_code not in (408, 425, 429) and error.status_code < 500:
                    raise Rejected("activation_failed" if path == "machines" else "rejected") from None
                failure = TemporaryFailure("server_unavailable")
            except TemporaryFailure as error:
                failure = error
            except SSLError:
                # A failed trust check is not evidence that the server is unreachable.
                raise LicenseError("The licensing connection could not be verified") from None
            except (ConnectionError, TimeoutError, CurlConnectionError, CurlTimeout):
                failure = TemporaryFailure("network_unavailable")
            except Exception:
                failure = TemporaryFailure("malformed_response")
            if attempt + 1 == attempts:
                raise failure from None
            await asyncio.sleep(0.1)
        raise TemporaryFailure

    async def import_license(self, blob: bytes | str) -> LicenseStatus:
        if self._closed:
            raise LicenseError("The licensing client is closed")
        raw = license_bytes(blob)
        try:
            text = raw.decode("utf-8").strip()
            if text.startswith("key/"):
                key = text
            else:
                envelope = json.loads(text)
                if type(envelope["schema"]) is not int or envelope["schema"] != 2:
                    raise BetaLicenseError(BETA_MESSAGE)
                key = envelope["license_key"]
            claims = self.verify_key(key)
        except BetaLicenseError:
            raise
        except (ValueError, KeyError, TypeError, RecursionError):
            raise LicenseError("Import a valid production license file or signed key") from None
        license_id = claims["license"]["id"]
        lic_expiry = claims["license"]["expiry"]
        async with self._state() as state:
            # A replacement must never redirect or discard an outstanding seat release.
            if pending := state.get("pending_deactivation"):
                return LicenseStatus("deactivation_pending", False, next_check_at=pending["retry_at"])
            state["active"] = license_id
            record = state["licenses"].setdefault(
                license_id,
                {
                    "key": key,
                    "first_import": self.clock(),
                    "activated": False,
                    "license_expiry": lic_expiry,
                },
            )
            if record["key"] != key:
                raise LicenseError("A different credential already exists for this license")
            if "license_expiry" not in record or record.get("license_expiry") != lic_expiry:
                record["license_expiry"] = lic_expiry
            identity = (license_id, state["installation_id"])
        return await self._check(force=True, guest=False, expected_identity=identity)

    async def _machine_id(self, fingerprint: str, license_id: str, key: str, *, releasing: bool = False) -> str:
        """Only act on a machine matching the installation and its active license."""
        response = await self._request("GET", "machines/" + fingerprint, key, releasing=releasing)
        try:
            machine = response["data"]
            if (machine["type"] != "machines" or machine["attributes"]["fingerprint"] != fingerprint
                    or machine["relationships"]["license"]["data"]["id"] != license_id):
                raise ValueError
            return str(uuid.UUID(machine["id"]))
        except (ValueError, TypeError, KeyError, AttributeError):
            raise TemporaryFailure("activation_incomplete") from None

    async def _refresh(
        self,
        state: dict[str, Any],
        record: dict[str, Any],
        license_id: str,
    ) -> dict[str, Any]:
        key = record["key"]
        fingerprint = state["installation_id"]
        needs_machine = ("NO_MACHINE", "NO_MACHINES", "FINGERPRINT_SCOPE_MISMATCH")

        async def validate() -> dict[str, Any]:
            response = await self._request(
                "POST", "licenses/actions/validate-key", key,
                json_data={"meta": {"key": key, "scope": {
                    "fingerprint": fingerprint, "product": self.product_id, "policy": self.policy_id,
                }}},
            )
            meta = response.get("meta")
            data = response.get("data")
            if isinstance(meta, dict) and meta.get("valid") is False and meta.get("code") not in needs_machine:
                require_valid(meta)
            if (not isinstance(meta, dict) or type(meta.get("valid")) is not bool
                    or not isinstance(meta.get("code"), str)):
                raise TemporaryFailure("malformed_response")
            if not isinstance(data, dict):
                raise TemporaryFailure("malformed_response")
            if (data.get("type") != "licenses" or data.get("id") != license_id
                    or data["relationships"]["account"]["data"]["id"] != self.account_id
                    or data["relationships"]["product"]["data"]["id"] != self.product_id
                    or data["relationships"]["policy"]["data"]["id"] != self.policy_id):
                raise Rejected("rejected")
            # Lifetime validation must succeed without an expiration code.
            if meta["valid"] and meta["code"] != "VALID":
                raise Rejected("rejected")
            return meta

        def require_valid(meta: dict[str, Any]) -> None:
            if not meta["valid"]:
                code = meta.get("code")
                if not isinstance(code, str):
                    raise Rejected("rejected")
                raise Rejected({
                    "SUSPENDED": "suspended", "BANNED": "revoked",
                    "EXPIRED": "rejected", "NOT_FOUND": "not_found",
                    "TOO_MANY_MACHINES": "installation_limit",
                    "MACHINE_LIMIT_EXCEEDED": "installation_limit",
                }.get(code, "rejected"))

        meta = await validate()
        if not meta["valid"]:
            creation_uncertain = False
            try:
                await self._request("POST", "machines", key, json_data={"data": {
                    "type": "machines", "attributes": {"fingerprint": fingerprint},
                    "relationships": {"license": {"data": {"type": "licenses", "id": license_id}}},
                }})
            except Rejected as error:
                if error.state != "machine_conflict":
                    raise
            except TemporaryFailure:
                # The server may have committed creation before the connection timed out.
                creation_uncertain = True
            # Reconcile a lost response and a successful creation with the same single check.
            meta = await validate()
            if creation_uncertain and not meta["valid"]:
                raise TemporaryFailure("activation_incomplete")
        require_valid(meta)
        validated_at = self.clock()
        machine_id = await self._machine_id(fingerprint, license_id, key)
        certificate = (await self._request(
            "POST",
            "machines/" + machine_id + "/actions/check-out",
            key,
            json_data={"meta": {
                "ttl": WEEK,
                "algorithm": "base64+ed25519",
                "include": ["license"],
            }},
        ))["data"]["attributes"]["certificate"]
        permit = self.verify_permit(
            certificate,
            license_id=license_id,
            installation_id=fingerprint,
            now=self.clock(),
        )
        if permit["machine_id"] != machine_id:
            raise LicenseError("The renewed permit is for another machine")
        if permit["expiry"] <= self.clock():
            raise LicenseError("The renewed permit has already expired")
        license_expiry = permit["license_expiry"]
        record.update(
            permit=certificate,
            activated=True,
            blocked=None,
            offline=False,
            retry_at=0,
            failures=0,
            renewed=permit["issued"],
            permit_expiry=permit["expiry"],
            last_successful_validation=validated_at,
            cache_version=2,
            license_expiry=license_expiry,
        )
        record.pop("emergency_permit", None)
        record.pop("failure", None)
        return permit

    def _emergency_claims(self, state: dict, record: dict, license_id: str, now: float,
                          *, nonce: str | None = None) -> dict:
        if self.emergency_public_key is None:
            raise LicenseError("Emergency licensing is not configured")
        return verify_emergency_permit(
            record["emergency_permit"], self.emergency_public_key,
            key=record["key"], license_id=license_id,
            installation_id=state["installation_id"], now=now, nonce=nonce,
        )

    async def _refresh_emergency(self, state: dict, record: dict, license_id: str, now: float) -> None:
        if self.emergency_public_key is None:
            return
        if record.get("emergency_permit"):
            try:
                cached = self._emergency_claims(state, record, license_id, now)
            except LicenseError:
                record.pop("emergency_permit", None)
            else:
                if cached["exp"] > now and now - cached["iat"] < DAY:
                    record["blocked"] = None
                    return
        # A normal Tor check never crosses over to the public fallback.
        if getattr(self.core, "tor_enabled", False) is True:
            return
        nonce = secrets.token_hex(32)
        try:
            async with asyncio.timeout(25):
                response = await self.core.request(
                    EMERGENCY_URL, method="POST", json_data={
                        "license_key": record["key"], "installation_id": state["installation_id"],
                        "nonce": nonce,
                    },
                    headers={"Accept": "application/json", "Content-Type": "application/json",
                             "User-Agent": "PornFetch-license-client"},
                    allow_redirects=False, timeout=(5, 20), retry_non_idempotent=False,
                )
            if response.status_code != 200:
                return
            certificate = response.json()["permit"]
            claims = verify_emergency_permit(
                certificate, self.emergency_public_key, key=record["key"], license_id=license_id,
                installation_id=state["installation_id"], now=self.clock(), nonce=nonce,
            )
            if claims["exp"] <= self.clock():
                raise LicenseError("The emergency permit has expired")
        except (KeyError, TypeError, ValueError, AttributeError, RecursionError,
                ConnectionError, TimeoutError, RequestException, SNILeak,
                AccessDeniedError, HTTPStatusError):
            return  # Keep the original primary failure and any existing valid grace.
        record.update(emergency_permit=certificate, blocked=None)

    async def check_as_guest(self, *, consent: bool) -> LicenseStatus | None:
        """One explicit attempt. Only signed renewals or server denials are committed."""
        if consent is not True or self._checked_identity is None or self._closed:
            return None
        from .transport import guest_transport

        # Keep the regular client's transport intact throughout every await.
        guest = copy(self)
        try:
            async with guest_transport() as transport:
                guest.core = transport
                return await guest._check(force=True, guest=True)
        except _GuestUnverified:
            return None

    async def check(self, *, force: bool = False) -> LicenseStatus:
        return await self._check(force=force, guest=False)

    async def _check(
        self, *, force: bool, guest: bool,
        expected_identity: tuple[str, str] | None = None, releasing: bool = False,
    ) -> LicenseStatus:
        if self._closed:
            raise LicenseError("The licensing client is closed")
        async with self._state() as state:
            now = self.clock()
            license_id = state.get("active")
            identity = (license_id, state["installation_id"]) if license_id else None
            if guest and identity != self._checked_identity:
                raise _GuestUnverified
            # Import and deactivation persist intent first. Another frontend can
            # finish a release or change the selection before this transaction.
            if expected_identity is not None:
                if identity != expected_identity:
                    prior_id, installation = expected_identity
                    if (releasing and not license_id and state["installation_id"] == installation
                            and state["licenses"].get(prior_id, {}).get("blocked") == "deactivated"):
                        self._checked_identity = None
                        return LicenseStatus("deactivated", False)
                    return LicenseStatus("deactivation_failed" if releasing else "activation_incomplete", False)
                if releasing and "pending_deactivation" not in state:
                    return LicenseStatus("deactivation_failed", False)
            self._checked_identity = identity
            if not license_id:
                return LicenseStatus("unlicensed", False)
            record = state["licenses"][license_id]
            try:
                claims = self.verify_key(record["key"])
                if claims["license"]["id"] != license_id:
                    raise LicenseError("Cached license identity mismatch")
            except BetaLicenseError:
                return LicenseStatus("beta_license", False)
            except LicenseError:
                return LicenseStatus("invalid_signature", False)
            if pending := state.get("pending_deactivation"):
                if guest:
                    raise _GuestUnverified
                if expected_identity is not None and not releasing:
                    return LicenseStatus("deactivation_pending", False, next_check_at=pending["retry_at"])
                retry = force or self._startup_pending or now >= pending["retry_at"]
                self._startup_pending = False
                if not retry:
                    return LicenseStatus("deactivation_pending", False, next_check_at=pending["retry_at"])
                return await self._release_machine(state, record)
            expected = self.anchor_wall + (self.monotonic() - self.anchor_mono)
            rollback = now < max(state.get("last_seen", now), expected) - 300
            if guest:
                # Another frontend may have refreshed, rejected or replaced the license
                # while the user was reading the disclosure.
                if (record.get("blocked") or not record.get("offline") or record.get("failure") not in OUTAGES
                        or rollback or now < record["first_import"] or timestamp(claims["license"]["created"]) > now + 300):
                    raise _GuestUnverified
                # An existing permit cannot stand in for the new nonce-bound reply.
                record.pop("emergency_permit", None)
            state["last_seen"] = max(now, state.get("last_seen", now))
            startup = self._startup_pending
            self._startup_pending = False
            server_rejected = False
            if force or startup or (rollback and now >= record.get("retry_at", 0)) or now >= self._next_check(record):
                try:
                    await self._refresh(state, record, license_id)
                    if guest and abs(record["renewed"] - record["last_successful_validation"]) > 300:
                        raise _GuestUnverified
                except (TemporaryFailure, AttributeError, KeyError, TypeError) as error:
                    failures = min(record.get("failures", 0) + 1, 7)
                    record.update(
                        offline=True,
                        failure=error.state if isinstance(error, TemporaryFailure) else "malformed_response",
                        failures=failures,
                        retry_at=self.clock() + min(60 * 2 ** (failures - 1), 3600),
                    )
                    if isinstance(error, TemporaryFailure) and error.state in OUTAGES:
                        await self._refresh_emergency(state, record, license_id, self.clock())
                    if guest and not record.get("emergency_permit"):
                        raise _GuestUnverified from None
                except Rejected as error:
                    record.pop("emergency_permit", None)
                    record.update(blocked=error.state, retry_at=self.clock() + 60)
                    server_rejected = True
                except FuturePermitError:
                    if guest:
                        raise _GuestUnverified from None
                    record.pop("emergency_permit", None)
                    record.update(blocked="clock_mismatch", retry_at=self.clock() + 60)
                except LicenseError:
                    if guest:
                        raise _GuestUnverified from None
                    record.pop("emergency_permit", None)
                    record.update(blocked="invalid_signature", retry_at=self.clock() + 60)
            now = self.clock()
            state["last_seen"] = max(now, state.get("last_seen", now))
            license_expiry = record.get("license_expiry")
            if rollback or now < record["first_import"] or timestamp(claims["license"]["created"]) > now + 300:
                return LicenseStatus("clock_invalid", False, license_expires_at=license_expiry)
            if record.get("blocked"):
                if (record["blocked"] == "deactivated" and record.get("offline")
                        and record.get("failure") in {"network_unavailable", "server_unavailable"}):
                    return LicenseStatus(
                        "reactivation_required", False, license_expires_at=license_expiry,
                        failure=record["failure"],
                    )
                return LicenseStatus(
                    record["blocked"], False,
                    license_expires_at=license_expiry,
                    server_rejected=server_rejected, next_check_at=self._next_check(record),
                )
            if (record.get("emergency_permit") and record.get("offline")
                    and record.get("failure") in {"network_unavailable", "server_unavailable"}):
                try:
                    emergency = self._emergency_claims(state, record, license_id, now)
                except LicenseError:
                    return LicenseStatus("invalid_signature", False)
                if now < emergency["exp"]:
                    return LicenseStatus(
                        "emergency_access", True, expires_at=emergency["exp"],
                        next_check_at=self._next_check(record),
                        failure=record.get("failure"),
                    )
                if guest:
                    raise _GuestUnverified
            if record["activated"] and record.get("cache_version") == 2:
                try:
                    permit = self.verify_permit(
                        record["permit"], license_id=license_id,
                        installation_id=state["installation_id"], now=now,
                    )
                    last_success = record["last_successful_validation"]
                    if not permit["issued"] - 300 <= last_success <= permit["issued"] + 300:
                        raise LicenseError("Invalid cached validation time")
                except (LicenseError, KeyError):
                    return LicenseStatus("invalid_signature", False)
                expiry = min(permit["expiry"], last_success + WEEK)
                lic_exp = permit["license_expiry"]
                return LicenseStatus(
                    "expired_grace" if now >= expiry
                    else "offline_grace" if record.get("offline")
                    else "valid",
                    now < expiry, expires_at=expiry, license_expires_at=lic_exp,
                    next_check_at=self._next_check(record), failure=record.get("failure") if record.get("offline") else None,
                )
            # Only a transport outage can unlock a never-activated, signed production key.
            # Reimport/restart never moves first_import; rejection above remains sticky
            # until primary validation or a manually enabled emergency permit clears it.
            if not record["activated"] and record.get("failure") == "network_unavailable":
                expiry = record["first_import"] + INITIAL_GRACE
                return LicenseStatus(
                    "initial_offline_grace" if now < expiry else "initial_grace_expired",
                    now < expiry, expires_at=expiry, license_expires_at=license_expiry,
                    next_check_at=self._next_check(record),
                    failure="network_unavailable",
                )
            return LicenseStatus(record.get("failure", "activation_required"), False, next_check_at=self._next_check(record))

    @staticmethod
    def _next_check(record: dict) -> float:
        """Share the normal renewal schedule with the displayed next check."""
        if record.get("retry_at", 0) > 0:
            return record["retry_at"]
        if record.get("cache_version") != 2:
            return 0
        renewal = record.get("renewed", 0) + DAY
        return min(renewal, record.get("permit_expiry", renewal))

    async def deactivate(self) -> LicenseStatus:
        if self._closed:
            raise LicenseError("The licensing client is closed")
        async with self._state() as state:
            license_id = state.get("active")
            if not license_id:
                return LicenseStatus("unlicensed", False)
            record = state["licenses"][license_id]
            identity = (license_id, state["installation_id"])
            if self._checked_identity is not None and identity != self._checked_identity:
                return LicenseStatus("deactivation_failed", False)
            if self.verify_key(record["key"])["license"]["id"] != license_id:
                return LicenseStatus("deactivation_failed", False)
            # Commit intent before network I/O. A cancelled request or a lost DELETE
            # response is reconciled by looking up this installation again.
            state["pending_deactivation"] = {
                "installation_id": state["installation_id"], "license_id": license_id, "retry_at": 0,
            }
        return await self._check(force=True, guest=False, expected_identity=identity, releasing=True)

    async def _release_machine(self, state: dict, record: dict) -> LicenseStatus:
        fingerprint = state["installation_id"]
        try:
            machine_id = await self._machine_id(fingerprint, state["active"], record["key"], releasing=True)
            await self._request("DELETE", "machines/" + machine_id, record["key"], releasing=True)
        except TemporaryFailure as error:
            if error.state in OUTAGES or error.state == "malformed_response":
                retry_at = self.clock() + 60
                state["pending_deactivation"]["retry_at"] = retry_at
                return LicenseStatus("deactivation_pending", False, next_check_at=retry_at)
            state.pop("pending_deactivation")
            return LicenseStatus("deactivation_failed", False)
        except Rejected as error:
            if error.state != "not_found":
                state.pop("pending_deactivation")
                return LicenseStatus("deactivation_failed", False)
        except (KeyError, TypeError, ValueError, AttributeError):
            state.pop("pending_deactivation")
            return LicenseStatus("deactivation_failed", False)
        state.pop("pending_deactivation")
        record.pop("emergency_permit", None)
        record.update(blocked="deactivated", permit=None, activated=True, retry_at=0)
        state.pop("active", None)
        self._checked_identity = None
        return LicenseStatus("deactivated", False)
