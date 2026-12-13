"""Loopback resolver lifetime when a UDP peer stops listening."""
import errno
import socket
import unittest
from unittest.mock import Mock, patch

from curl_cffi import CurlOpt

from src.shared.encrypted_dns import _exchange, _Resolver, resolver_endpoint


class ResolverTests(unittest.TestCase):
    def test_doh_passes_the_ca_path_only_through_the_native_option(self):
        query = b"\x00\x01\x01\x00\x00\x01" + bytes(6)
        answer = query[:2] + b"\x81\x80" + query[4:]
        with (patch("src.shared.encrypted_dns.certifi.where", return_value="証明書.pem"),
              patch("src.shared.encrypted_dns.curl_ca_path", return_value=b"CERT~1.PEM") as encode,
              patch("src.shared.encrypted_dns.requests.Session") as session):
            send = session.return_value.__enter__.return_value.post
            send.return_value = Mock(status_code=200, headers={"content-type": "application/dns-message"}, content=answer)
            self.assertEqual(_exchange(query, resolver_endpoint("https://127.0.0.1/query"), None), answer)
            encode.assert_called_once_with("証明書.pem")
            options = session.call_args.kwargs
            self.assertIs(options["verify"], True)
            self.assertFalse(options["trust_env"])
            self.assertEqual(options["curl_options"][CurlOpt.CAINFO], b"CERT~1.PEM")

    def test_listener_keeps_serving_other_clients_after_datagram_errors(self):
        peer = ("127.0.0.1", 51234)
        query = b"\x00\x01\x01\x00\x00\x01" + bytes(6) + b"\x05other\x07invalid\0\0\1\0\1"
        # A proxy-only lookup of a different name gets a local NXDOMAIN.
        sock = Mock(spec=socket.socket)
        with patch("src.shared.encrypted_dns.socket.socket", return_value=sock):
            sock.getsockname.return_value = ("127.0.0.1", 51000)
            resolver = _Resolver(None, None, "gateway.invalid", True, None, "prefer")
        resolver.users = 1

        def finish(*_):
            resolver.users = 0

        sock.recvfrom.side_effect = [
            ConnectionResetError("closed UDP peer"),
            OSError(errno.EMSGSIZE, "oversized datagram"),
            (query + bytes(4096), peer),
            (query, peer),
            TimeoutError(),
        ]
        sock.sendto.side_effect = finish
        resolver.serve()
        sock.sendto.assert_called_once_with(query[:2] + b"\x81\x83" + query[4:], peer)
        sock.close.assert_called_once()

    def test_listener_does_not_hide_unrelated_socket_errors(self):
        resolver = _Resolver(None, None, "gateway.invalid", True, None, "prefer")
        resolver.sock.close()
        with self.assertRaises(OSError):
            resolver.serve()
