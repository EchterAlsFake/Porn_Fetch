"""Platform-protected keys. Secret bytes cross only memory-backed native interfaces."""
import ctypes
import os
import socket
import struct
import sys
import uuid
from pathlib import Path

from . import canonical, decode, encode


def ios_key(op, name, data):
    fn = ctypes.CDLL(None).pf_vault_key
    fn.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_void_p]
    fn.restype = ctypes.c_int
    buf = ctypes.create_string_buffer(data, 32)
    try:
        if not fn(("available", "enroll", "unlock", "forget").index(op), name.encode(), buf):
            raise ValueError("Device authorization unavailable")
        return buf.raw
    finally:
        ctypes.memset(buf, 0, len(buf))


def android_key(op, name, data):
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
            size, = struct.unpack("!I", stream.read(4))
            if size not in (1, 32, 60):
                raise ValueError("Device authorization cancelled or unavailable")
            result = stream.read(size)
        if len(result) != size or result == b"\0":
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
        self.call("forget", self.name(provider, params))
