"""Opt-in local account sessions. Only ciphertext and public unlock parameters reach disk."""
from __future__ import annotations

import base64
import json
import os
import tempfile
from pathlib import Path

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from src.shared.account_capabilities import ACCOUNT_PROVIDERS


def encode(value: bytes) -> str:
    return base64.b64encode(value).decode("ascii")


def decode(value: str) -> bytes:
    return base64.b64decode(value, validate=True)


def canonical(value) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


class Passphrase:
    @staticmethod
    def derive(secret, salt):
        if not isinstance(secret, str) or len(secret.strip()) < 15 or len(secret) > 256 or secret.strip().isdecimal():
            raise ValueError("A passphrase of at least 15 characters is required")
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
    import sys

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

    def path(self, provider):
        if provider not in ACCOUNT_PROVIDERS:
            raise ValueError("Unknown provider")
        return self.directory / (provider + ".vault")

    def read(self, provider):
        with self.path(provider).open("rb") as stream:
            raw = stream.read(self.MAX_SIZE + 1)
        if len(raw) > self.MAX_SIZE:
            raise ValueError("Oversized vault")
        record = json.loads(raw)
        header = record["header"]
        if header["version"] != 1 or header["provider"] != provider or not isinstance(header["method"], str):
            raise ValueError("Invalid account vault")
        return record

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
        nonce = os.urandom(12)
        try:
            encrypted = AESGCM(key).encrypt(nonce, canonical(payload), canonical(header))
            result = canonical({"header": header, "nonce": encode(nonce), "data": encode(encrypted)})
            if len(result) > self.MAX_SIZE:
                raise ValueError("Oversized account session")
            return result
        except BaseException:
            self.release(header)
            raise

    def publish(self, provider, record):
        self.directory.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=self.directory, delete=False) as staged:
            try:
                staged.write(record)
                staged.flush()
                os.fsync(staged.fileno())
                staged.close()
                # Create-only: two app instances cannot replace each other's account.
                os.link(staged.name, self.path(provider))
            finally:
                Path(staged.name).unlink(missing_ok=True)

    def open(self, provider, secret):
        record = self.read(provider)
        header = record["header"]
        key = self.methods[header["method"]].unlock(provider, secret, header["parameters"])
        return json.loads(AESGCM(key).decrypt(decode(record["nonce"]), decode(record["data"]), canonical(header)))

    def release(self, header):
        protector = self.methods.get(header["method"])
        forget = getattr(protector, "forget", None)
        if forget is not None:
            forget(header["provider"], header["parameters"])

    def remove_file(self, provider):
        try:
            header = self.read(provider)["header"]
        except (FileNotFoundError, ValueError, KeyError, TypeError):
            header = None
        self.path(provider).unlink(missing_ok=True)
        return header

    def forget(self, provider):
        header = self.remove_file(provider)
        if header:
            self.release(header)
