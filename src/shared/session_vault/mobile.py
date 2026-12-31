"""Platform-protected keys. Secret bytes cross only memory-backed native interfaces."""
import ctypes
import os
import socket
import struct
import sys
import uuid
from pathlib import Path

from . import canonical, decode, encode


class IOSVaultError(ValueError):
    """Only these public outcomes cross the native boundary. No Keychain details."""

    def __init__(self, code):
        self.issue = {
            0: "biometric_unavailable", -1: "biometric_cancelled", -2: "biometric_locked",
            -3: "biometric_missing", -4: "biometric_rejected",
        }.get(code, "biometric_failure")
        super().__init__(self.issue)


def ios_key(op, name, data):
    if len(data) != (32 if op == "enroll" else 0):
        raise ValueError("Invalid iOS vault input")
    fn = ctypes.CDLL(None).pf_vault_key
    fn.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_void_p]
    fn.restype = ctypes.c_int
    buf = ctypes.create_string_buffer(data, 32)
    try:
        result = fn(("available", "enroll", "unlock", "forget").index(op), name.encode(), buf)
        if result != 1:
            raise IOSVaultError(result)
        return buf.raw if op == "unlock" else b""
    finally:
        ctypes.memset(buf, 0, len(buf))


def android_key(op, name, data):
    expected = {"available": 1, "forget": 1, "enroll": 60, "unlock": 32}
    if op not in expected or len(data) != {"enroll": 32, "unlock": 60}.get(op, 0):
        raise ValueError("Invalid Android vault input")
    endpoint = (Path(os.environ["ANDROID_PRIVATE"]) / "pf-vault-endpoint").read_text("ascii")
    payload = canonical({"op": op, "name": name, "data": encode(data)})
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(2 if op == "available" else 70)
        sock.connect("\0" + endpoint)
        _, uid, _ = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if uid != os.getuid():
            raise ValueError("Unexpected peer")
        sock.sendall(struct.pack("!I", len(payload)) + payload)
        with sock.makefile("rb") as stream:
            header = stream.read(4)
            if len(header) != 4:
                raise ValueError("Incomplete Android vault response")
            size, = struct.unpack("!I", header)
            if size != expected[op]:
                raise ValueError("Device authorization cancelled or unavailable")
            result = stream.read(size)
        if len(result) != size or (size == 1 and result != b"\1"):
            raise ValueError("Device authorization unavailable")
        return result


class MobileKey:
    @staticmethod
    def call(op, name="", data=b""):
        return (ios_key if sys.platform == "ios" else android_key)(op, name, data)

    @classmethod
    def available(cls):
        try:
            cls.call("available")
            return True
        except (OSError, KeyError, ValueError, AttributeError, struct.error):
            return False

    @staticmethod
    def name(provider, params):
        return "pfvault." + provider + "." + uuid.UUID(params["id"]).hex

    def enroll(self, provider, secret):
        key = os.urandom(32)
        params = {"id": uuid.uuid4().hex}
        result = self.call("enroll", self.name(provider, params), key)
        if sys.platform != "ios":
            params["wrapped"] = encode(result)
        return key, params

    def unlock(self, provider, secret, params):
        return self.call("unlock", self.name(provider, params), decode(params.get("wrapped", "")))

    def forget(self, provider, params):
        try:
            name = self.name(provider, params)
        except (ValueError, KeyError, TypeError, AttributeError):
            # A corrupt reference cannot identify a key. Still allow local removal.
            return
        self.call("forget", name)
