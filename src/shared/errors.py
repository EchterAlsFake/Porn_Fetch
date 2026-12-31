from collections.abc import Iterator

from base_api.modules.errors import MetadataWriteError as _BaseMetadataWriteError


class _Messages:
    invalid_input = "The URL or input is invalid or unsupported."
    cookies_not_found = "No matching browser cookies were found."
    something_stupid_happened = "An unexpected internal state was reached."
    metadata_write_error = "Could not write metadata into the downloaded file."
    update_failed = "The update check failed."
    sni_leak = "SNI privacy verification failed and the request was stopped."


TRANSLATE_ERRORS = _Messages()


class InvalidInput(Exception):
    def __init__(self, msg=TRANSLATE_ERRORS.invalid_input):
        super().__init__(msg)
        self.msg = msg


class CookiesNotFound(Exception):
    def __init__(self, msg: str = TRANSLATE_ERRORS.cookies_not_found):
        super().__init__(msg)
        self.msg = msg


class LoginError(Exception):
    def __init__(self, msg: str):
        super().__init__(msg)
        self.msg = msg


class SomethingStupidHappened(Exception):
    def __init__(self, msg: str = TRANSLATE_ERRORS.something_stupid_happened):
        super().__init__(msg)
        self.msg = msg


class MetadataWriteError(_BaseMetadataWriteError):
    def __init__(self, msg: str = TRANSLATE_ERRORS.metadata_write_error):
        super().__init__(msg)
        self.msg = msg


class UpdateCheckFailed(Exception):
    def __init__(self, msg: str = TRANSLATE_ERRORS.update_failed):
        super().__init__(msg)
        self.msg = msg


class SNILeak(Exception):
    def __init__(self, msg: str = TRANSLATE_ERRORS.sni_leak):
        super().__init__(msg)
        self.msg = msg


class AppNetworkError(Exception):
    pass


class AppNotFoundError(Exception):
    pass


class AppBotBlocked(Exception):
    pass


def provider_errors(error: BaseException, *, include_context: bool = False) -> Iterator[BaseException]:
    """Walk explicit causes and provider item, page, source and retry wrappers."""
    pending = [error]
    seen = set()
    while pending:
        current = pending.pop()
        if id(current) in seen:
            continue
        seen.add(id(current))
        yield current
        if include_context and current.__context__ is not None:
            pending.append(current.__context__)
        if isinstance(current, BaseExceptionGroup):
            pending.extend(current.exceptions)
        for cause in (current.__cause__, getattr(current, "original_error", None), getattr(current, "last_error", None)):
            if isinstance(cause, BaseException):
                pending.append(cause)
        sources = getattr(current, "errors", None)
        if isinstance(sources, (tuple, list)):
            pending.extend(source for source in sources if isinstance(source, BaseException))
