"""Opt-in connection checks. Return fixed messages, never addresses or response bodies."""
from __future__ import annotations

from copy import copy

from curl_cffi.const import CurlInfo

from .errors import SNILeak
from .media_routing import require_network_choice
from .post_quantum import PostQuantumError, mode_for
from .service_transport import ServiceCore
from .tor_runtime import ONION_CONNECT_TIMEOUT
from .tor_transport import MediaCore
from .translation_markers import QT_TRANSLATE_NOOP

TRACE = "https://crypto.cloudflare.com/cdn-cgi/trace"
EXIT_CHECK = "https://check.torproject.org/api/ip"
METADATA = "https://api.pornfetch.to/repo/cli/metadata/root.json"


async def _check_media(config, settings):
    tor = config.service_transport == "tor_all"
    async with MediaCore(config, settings=settings) as core:
        assert core.session is not None
        core.session.curl_infos = [CurlInfo.USED_PROXY]
        response = await core.session.get(EXIT_CHECK if tor else TRACE, timeout=20,
                                          allow_redirects=False, verify=True, discard_cookies=True)
        if response.status_code != 200:
            raise ConnectionError
        proxied = response.infos[CurlInfo.USED_PROXY]
        if config.proxy and not proxied:
            raise ConnectionError
        if tor:
            if response.json().get("IsTor") is not True:
                return [QT_TRANSLATE_NOOP("NetworkCheck", "The Tor Project could not confirm a Tor exit.")]
            return [QT_TRANSLATE_NOOP("NetworkCheck", "The Tor Project confirmed a Tor exit for media requests.")]

        result = [QT_TRANSLATE_NOOP("NetworkCheck", "The test request used a proxy.") if proxied else
                  QT_TRANSLATE_NOOP("NetworkCheck", "The test request connected directly.")]
        fields = response.content.splitlines()
        if b"sni=encrypted" in fields:
            result.append(QT_TRANSLATE_NOOP("NetworkCheck", "Cloudflare confirmed ECH on this connection."))
        elif config.require_ech:
            raise SNILeak()
        elif b"sni=plaintext" in fields and (config.proxy or "").lower().startswith("https://"):
            result.append(QT_TRANSLATE_NOOP("NetworkCheck", "The HTTPS proxy can see Cloudflare’s name. The link to the proxy is encrypted."))
        elif b"sni=plaintext" in fields and not proxied:
            result.append(QT_TRANSLATE_NOOP("NetworkCheck", "The connection to Cloudflare used a cleartext website name."))
        else:
            result.append(QT_TRANSLATE_NOOP("NetworkCheck", "Cloudflare did not confirm ECH."))
        if b"kex=X25519MLKEM768" in fields:
            result.append(QT_TRANSLATE_NOOP("NetworkCheck", "Cloudflare confirmed hybrid key exchange (X25519MLKEM768) on this connection."))
        elif mode_for(config) == "strict":
            raise PostQuantumError("The test server did not confirm hybrid key exchange.")
        else:
            result.append(QT_TRANSLATE_NOOP("NetworkCheck", "Cloudflare did not confirm hybrid key exchange on this connection."))
        return result


async def check_network(configuration, settings=None):
    """Use a fresh session with the applied route, including the Tor-only services mode."""
    if settings is None:
        settings = configuration
    require_network_choice(settings)
    config = copy(configuration)
    config.cookies = None
    config.verify_ssl = True
    config.request_attempts = 1
    try:
        result = await _check_media(config, settings)
    except PostQuantumError:
        result = [QT_TRANSLATE_NOOP("NetworkCheck", "Strict mode could not confirm hybrid TLS. Check the DNS provider, proxy and server.")]
    except SNILeak:
        result = [QT_TRANSLATE_NOOP("NetworkCheck", "The current privacy settings blocked the test request.")]
    except Exception:
        result = [QT_TRANSLATE_NOOP("NetworkCheck", "Could not verify the media connection. Check your network and try again.")]
    if not configuration.verify_ssl and configuration.proxy and config.service_transport != "tor_all":
        result.append(QT_TRANSLATE_NOOP("NetworkCheck", "Certificate checks are disabled for media. This test always verifies certificates."))
    if config.service_transport == "tor":
        try:
            async with ServiceCore(config) as service:
                reply = await service.request(METADATA, timeout=(ONION_CONNECT_TIMEOUT, 20))
                if reply.status_code != 200 or "signed" not in reply.json():
                    raise ConnectionError
        except PostQuantumError:
            result.append(QT_TRANSLATE_NOOP("NetworkCheck", "Strict mode blocks the onion service."))
        except Exception:
            result.append(QT_TRANSLATE_NOOP("NetworkCheck", "Could not reach the Porn Fetch onion service."))
        else:
            result.append(QT_TRANSLATE_NOOP("NetworkCheck", "Reached the Porn Fetch onion service through Tor."))
    return result
