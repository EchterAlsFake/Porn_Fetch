"""Non-exportable RSA wrapping keys in the Windows TPM Platform Crypto Provider."""
import ctypes as c
import os
import uuid
from contextlib import contextmanager

from . import decode, encode

P = c.c_void_p
D = c.c_uint32
W = c.c_wchar_p
SILENT = 0x40


def platform_available():
    try:
        info = (D * 4)()
        return c.windll.tbs.Tbsi_GetDeviceInfo(c.sizeof(info), info) == 0 and info[1] == 2
    except (AttributeError, OSError):
        return False


def call(name, types, *args):
    fn = getattr(c.windll.ncrypt, "NCrypt" + name)
    fn.argtypes = types
    fn.restype = c.c_int32
    if fn(*args) != 0:
        raise OSError("TPM operation failed")


def name_for(params):
    return "PornFetch.Vault." + uuid.UUID(params["name"]).hex


@contextmanager
def handles(params, create=False):
    provider, key = P(), P()
    call("OpenStorageProvider", [P, W, D], c.byref(provider), "Microsoft Platform Crypto Provider", 0)
    try:
        if create:
            call("CreatePersistedKey", [P, P, W, W, D, D], provider, c.byref(key), "RSA", name_for(params), 0, 0)
        else:
            call("OpenKey", [P, P, W, D, D], provider, c.byref(key), name_for(params), 0, SILENT)
        yield key
    finally:
        try:
            if key.value:
                call("FreeObject", [P], key)
        finally:
            call("FreeObject", [P], provider)


def _delete_key(key):
    # The Platform Crypto Provider rejects NCRYPT_SILENT_FLAG on deletion
    # with NTE_BAD_FLAGS. Successful deletion also frees the handle.
    call("DeleteKey", [P, D], key, 0)
    key.value = None


def protect(pin, params):
    creating = params is None
    if creating:
        params = {"name": uuid.uuid4().hex}
    source = os.urandom(32) if creating else decode(params["wrapped"])
    if not creating and not 0 < len(source) <= 512:
        raise ValueError("Invalid wrapped TPM key")
    with handles(params, creating) as key:
        # NCRYPT_PIN_PROPERTY takes a NUL-terminated UTF-16 PIN (Microsoft PCPTool).
        auth = c.create_unicode_buffer(pin)
        try:
            call("SetProperty", [P, W, P, D, D], key, "SmartCardPin", auth, c.sizeof(auth), 0)
        finally:
            c.memset(auth, 0, c.sizeof(auth))
        class OAEP(c.Structure):
            _fields_ = [("hash", W), ("label", P), ("size", D)]
        padding = OAEP("SHA256", None, 0)
        output = c.create_string_buffer(512)
        length = D()
        finalized = False
        try:
            if creating:
                call("FinalizeKey", [P, D], key, SILENT)
                finalized = True
            call("Encrypt" if creating else "Decrypt", [P, P, D, P, P, D, P, D],
                 key, source, len(source), c.byref(padding), output, len(output), c.byref(length), SILENT | 4)
            if creating:
                if not 0 < length.value <= len(output):
                    raise ValueError("Invalid TPM output")
                params["wrapped"] = encode(output[:length.value])
                return source, params
            if length.value != 32:
                raise ValueError("Invalid TPM output")
            return output[:32], params
        except BaseException:
            if finalized:
                _delete_key(key)
            raise
        finally:
            c.memset(output, 0, len(output))


def forget(params):
    with handles(params) as key:
        _delete_key(key)
