"""Certificate filenames for the native curl backend."""
import os

from .errors import SNILeak


def curl_ca_path(path: str | os.PathLike[str]) -> str | bytes:
    # On Windows curl_cffi 0.17.0 uses Python's preferred encoding for
    # filenames. In UTF-8 mode it can differ from the CRT used by BoringSSL.
    path = os.fspath(path)
    if os.name != "nt" or path.isascii():
        return path
    from _winapi import GetShortPathName

    try:
        return path.encode("mbcs", errors="strict")
    except UnicodeEncodeError:
        # A volume without short names may return the original Unicode path.
        # Never replace characters and risk opening a different trust bundle.
        try:
            return GetShortPathName(path).encode("mbcs", errors="strict")
        except (OSError, UnicodeEncodeError) as error:
            raise SNILeak("Move the certificate file to a path supported by Windows curl.") from error
