"""Desktop PIN with a second, random input kept in the user's native credential store."""
import os
import sys
import uuid

from cryptography.hazmat.primitives.kdf.scrypt import Scrypt

from . import decode, encode
from .hardware import validate_pin


class DesktopPin:
    SERVICE = "Porn Fetch · account sessions"

    def __init__(self, store):
        self.store = store

    @classmethod
    def system(cls):
        # Select only the native secret store. A configurable keyring backend can be plaintext.
        try:
            if sys.platform == "win32":
                from keyring.backends.Windows import WinVaultKeyring as NativeStore
            elif sys.platform == "darwin":
                from keyring.backends.macOS import Keyring as NativeStore
            elif sys.platform == "linux":
                from keyring.backends.SecretService import Keyring as NativeStore
            else:
                return None
            if NativeStore.priority > 0:
                store = NativeStore()
                if sys.platform == "win32":
                    store.persist = "local machine"
                return cls(store)
        except (ImportError, OSError, RuntimeError):
            return None

    @classmethod
    def entry(cls, provider, params):
        # Windows indexes credentials by target name. Keep each enrollment independent.
        return cls.SERVICE + "/" + provider + "/" + uuid.UUID(params["id"]).hex

    @staticmethod
    def derive(pin, device_secret):
        if len(device_secret) != 32:
            raise ValueError("Invalid credential-store secret")
        validate_pin(pin)
        return Scrypt(salt=device_secret, length=32, n=2**17, r=8, p=1).derive(pin.encode("ascii"))

    def enroll(self, provider, pin):
        params = {"id": uuid.uuid4().hex}
        device_secret = os.urandom(32)
        key = self.derive(pin, device_secret)
        self.store.set_password(self.entry(provider, params), provider, encode(device_secret))
        return key, params

    def unlock(self, provider, pin, params):
        secret = self.store.get_password(self.entry(provider, params), provider)
        if not secret:
            raise ValueError("Credential-store secret unavailable")
        return self.derive(pin, decode(secret))

    def forget(self, provider, params):
        self.store.delete_password(self.entry(provider, params), provider)
