"""Opt-in local account sessions. Only ciphertext and public unlock parameters reach disk."""
from __future__ import annotations

import base64
import json
import logging
import os
import sys
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from src.shared.account_capabilities import ACCOUNT_PROVIDERS

logger = logging.getLogger(__name__)


def encode(value: bytes) -> str:
    return base64.b64encode(value).decode("ascii")


def decode(value: str) -> bytes:
    return base64.b64decode(value, validate=True)


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


class Passphrase:
    @staticmethod
    def validate(secret):
        if not isinstance(secret, str) or len(secret.strip()) < 15 or len(secret) > 256 or secret.strip().isdecimal():
            raise ValueError("A passphrase of at least 15 characters is required")

    @staticmethod
    def derive(secret, salt):
        Passphrase.validate(secret)
        return Scrypt(salt=salt, length=32, n=2**17, r=8, p=1).derive(secret.encode())

    def enroll(self, provider, secret):
        salt = os.urandom(16)
        return self.derive(secret, salt), {"salt": encode(salt)}

    def unlock(self, provider, secret, params):
        salt = decode(params["salt"])
        if len(salt) != 16:
            raise ValueError("Invalid salt")
        return self.derive(secret, salt)


def protectors():
    from .hardware import FidoKey, TpmPin
    from .mobile import MobileKey

    result = {"passphrase": Passphrase()}
    if sys.platform in ("android", "ios") or os.environ.get("ANDROID_PRIVATE"):
        if MobileKey.available():
            result["biometric"] = MobileKey()
    else:
        from .desktop_pin import DesktopPin
        desktop_pin = DesktopPin.system()
        if desktop_pin:
            result["pin"] = desktop_pin
        if TpmPin.available():
            result["tpm"] = TpmPin()
        if FidoKey.available():
            result["fido"] = FidoKey()
    return result


class SessionVault:
    MAX_SIZE = 256 * 1024

    def __init__(self, directory: Path, methods=None):
        self.directory = directory
        self.methods = protectors() if methods is None else methods

    def refresh_biometrics(self) -> bool:
        """Refresh enrollment options. Existing keys remain addressable regardless."""
        from .mobile import MobileKey

        available = MobileKey.available()
        if available == ("biometric" in self.methods):
            return False
        if available:
            self.methods["biometric"] = MobileKey()
        else:
            self.methods.pop("biometric", None)
        return True

    def _stored_protector(self, method):
        protector = self.methods.get(method)
        if (protector is None and method == "biometric"
                and (sys.platform in ("android", "ios") or os.environ.get("ANDROID_PRIVATE"))):
            from .mobile import MobileKey
            return MobileKey()
        return protector

    def path(self, provider):
        if provider not in ACCOUNT_PROVIDERS:
            raise ValueError("Unknown provider")
        return self.directory / (provider + ".vault")

    def _read_record(self, provider):
        with self.path(provider).open("rb") as stream:
            raw = stream.read(self.MAX_SIZE + 1)
        if len(raw) > self.MAX_SIZE:
            raise ValueError("Oversized vault")
        try:
            record = json.loads(raw)
        except RecursionError:
            raise ValueError("Invalid account vault") from None
        header = record.get("header") if isinstance(record, dict) else None
        if (not isinstance(header, dict) or type(header.get("version")) is not int or header["version"] != 1
                or header.get("provider") != provider or not isinstance(header.get("method"), str)
                or not header["method"] or not isinstance(header.get("parameters"), dict)):
            raise ValueError("Invalid account vault")
        return record

    def _envelope(self, provider):
        record = self._read_record(provider)
        # Reject incomplete files before an unlock can trigger a native prompt.
        if not isinstance(record.get("nonce"), str) or not isinstance(record.get("data"), str):
            raise ValueError("Invalid account vault")
        nonce, data = decode(record["nonce"]), decode(record["data"])
        if len(nonce) != 12 or len(data) < 16:
            raise ValueError("Invalid account vault")
        return record, nonce, data

    def read(self, provider):
        return self._envelope(provider)[0]

    def method(self, provider):
        try:
            return self.read(provider)["header"]["method"]
        except FileNotFoundError:
            return ""
        except (OSError, ValueError, TypeError, KeyError):
            return "unavailable"

    def prepare(self, provider, method, secret, payload):
        """May prompt/block. The calling operation owns publication of the result."""
        self.path(provider)
        protector = self.methods[method]
        key, params = protector.enroll(provider, secret)
        header = {"version": 1, "provider": provider, "method": method, "parameters": params}
        try:
            nonce = os.urandom(12)
            encrypted = AESGCM(key).encrypt(nonce, canonical(payload), canonical(header))
            result = canonical({"header": header, "nonce": encode(nonce), "data": encode(encrypted)})
            if len(result) > self.MAX_SIZE:
                raise ValueError("Oversized account session")
            return result
        except BaseException:
            try:
                self.release(header)
            except Exception:
                logger.warning("Could not release an unpublished session key")
            raise

    def publish(self, provider, record):
        target = self.path(provider)
        if len(record) > self.MAX_SIZE:
            raise ValueError("Oversized account session")
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        staged = tempfile.NamedTemporaryFile(dir=self.directory, delete=False)
        try:
            with staged:
                staged.write(record)
                staged.flush()
                os.fsync(staged.fileno())
            # Create-only: two app instances cannot replace each other's account.
            os.link(staged.name, target)
        finally:
            try:
                Path(staged.name).unlink(missing_ok=True)
            except OSError:
                # The link is the commit point. Reporting failure afterwards
                # would cause the caller to destroy a successfully saved key.
                logger.warning("Could not remove a temporary encrypted session file")

    def open(self, provider, secret):
        record, nonce, data = self._envelope(provider)
        header = record["header"]
        protector = self._stored_protector(header["method"])
        if protector is None:
            raise KeyError(header["method"])
        key = protector.unlock(provider, secret, header["parameters"])
        return json.loads(AESGCM(key).decrypt(nonce, data, canonical(header)))

    def release(self, header):
        protector = self._stored_protector(header["method"])
        if protector is None and header["method"] in {"pin", "biometric", "tpm"}:
            raise RuntimeError("Account key storage is unavailable")
        forget = getattr(protector, "forget", None)
        if forget is not None:
            forget(header["provider"], header["parameters"])

    def _removal_header(self, provider):
        try:
            return self._read_record(provider)["header"]
        except (FileNotFoundError, ValueError, KeyError, TypeError):
            return None

    def forget(self, provider):
        # Keep the reference to the native key available for a retry if
        # the credential store is temporarily locked or offline.
        header = self._removal_header(provider)
        if header:
            self.release(header)
        self.path(provider).unlink(missing_ok=True)
