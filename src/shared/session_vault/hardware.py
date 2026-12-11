"""Desktop vault protectors. Hardware failures never select a software fallback."""
from __future__ import annotations

import os
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from . import decode, encode


class FidoKey:
    RP = "vault.pornfetch.localhost"

    @staticmethod
    def available():
        try:
            if sys.platform == "win32":
                from fido2.client.win_api import WEBAUTHN_API_VERSION
                # Version 6 introduces the PRF credential creation option.
                return WEBAUTHN_API_VERSION >= 6
            from fido2.client import Fido2Client  # noqa: F401
            return True
        except (ImportError, OSError, AttributeError):
            return False

    @contextmanager
    def client(self, secret):
        from fido2.client import DefaultClientDataCollector, Fido2Client, UserInteraction

        collector = DefaultClientDataCollector("https://" + self.RP)
        if sys.platform == "win32":
            from fido2.client.windows import WindowsClient
            yield WindowsClient(collector)
            return

        from fido2.hid import CtapHidDevice

        class Interaction(UserInteraction):
            def request_pin(self, permissions, rp_id):
                return secret or None

        for device in CtapHidDevice.list_devices():
            with device:
                client = Fido2Client(device, collector, user_interaction=Interaction())
                if "hmac-secret" in client.info.extensions:
                    yield client
                    return
        raise ValueError("Connect a FIDO2 key supporting hmac-secret")

    def enroll(self, provider, secret):
        with self.client(secret) as client:
            response = client.make_credential({
                "rp": {"id": self.RP, "name": "Porn Fetch"},
                "user": {"id": os.urandom(32), "name": provider, "displayName": provider},
                "challenge": os.urandom(32), "timeout": 60000,
                "pubKeyCredParams": [{"type": "public-key", "alg": -7}],
                "authenticatorSelection": {"authenticatorAttachment": "cross-platform",
                                           "residentKey": "discouraged", "userVerification": "required"},
                "extensions": {"prf": {}},
            })
            params = {"credential": encode(response.raw_id), "salt": encode(os.urandom(32))}
            return self._derive(client, params), params

    def _derive(self, client, params):
        response = client.get_assertion({
            "rpId": self.RP, "challenge": os.urandom(32), "timeout": 60000,
            "allowCredentials": [{"type": "public-key", "id": decode(params["credential"])}],
            "userVerification": "required", "extensions": {"prf": {"eval": {"first": decode(params["salt"])}}},
        }).get_response(0)
        if not response.response.authenticator_data.is_user_verified() or not response.response.authenticator_data.is_user_present():
            raise ValueError("Security key did not verify the user")
        result = response.client_extension_results.prf.results.first
        if len(result) != 32:
            raise ValueError("Missing security-key output")
        return result

    def unlock(self, provider, secret, params):
        with self.client(secret) as client:
            return self._derive(client, params)


def validate_pin(secret):
    if not isinstance(secret, str) or not (8 <= len(secret) <= 16 and secret.isascii() and secret.isdigit()):
        raise ValueError("The PIN must have 8–16 digits")


class TpmPin:
    tools = ("createprimary", "create", "load", "unseal")

    @classmethod
    def available(cls):
        if sys.platform == "win32":
            from .windows import platform_available
            return platform_available()
        return (sys.platform == "linux" and os.access("/dev/tpmrm0", os.R_OK | os.W_OK)
                and all(os.access("/usr/bin/tpm2_" + tool, os.X_OK) for tool in cls.tools))

    @staticmethod
    def run(directory, command, *args, data=b"", fds=()):
        return subprocess.run(
            ["/usr/bin/tpm2_" + command, "-T", "device:/dev/tpmrm0", *args],
            cwd=directory, input=data, capture_output=True, pass_fds=fds, timeout=30, check=True,
            env=dict(os.environ, TPM2TOOLS_AUTOFLUSH="yes"),
        ).stdout

    def operate(self, secret, params=None):
        validate_pin(secret)
        if sys.platform == "win32":
            from .windows import protect
            return protect(secret, params)
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            self.run(work, "createprimary", "-C", "o", "-G", "ecc", "-g", "sha256", "-c", "parent.ctx")
            fd = os.memfd_create("vault-auth")
            try:
                os.write(fd, secret.encode("ascii"))
                os.lseek(fd, 0, os.SEEK_SET)
                auth = "file:/proc/self/fd/" + str(fd)
                if params is None:
                    key = os.urandom(32)
                    self.run(work, "create", "-C", "parent.ctx", "-i", "-", "-u", "public", "-r", "private",
                             "-a", "fixedtpm|fixedparent|userwithauth", "-p", auth, data=key, fds=(fd,))
                    params = {name: encode((folder / name).read_bytes()) for name in ("public", "private")}
                    return key, params
                for name in ("public", "private"):
                    (folder / name).write_bytes(decode(params[name]))
                self.run(work, "load", "-C", "parent.ctx", "-u", "public", "-r", "private", "-c", "sealed.ctx")
                return self.run(work, "unseal", "-c", "sealed.ctx", "-p", auth, fds=(fd,)), params
            finally:
                os.close(fd)

    def enroll(self, provider, secret):
        return self.operate(secret)

    def unlock(self, provider, secret, params):
        return self.operate(secret, params)[0]

    def forget(self, provider, params):
        if sys.platform == "win32" and "name" in params:
            from .windows import forget
            forget(params)
