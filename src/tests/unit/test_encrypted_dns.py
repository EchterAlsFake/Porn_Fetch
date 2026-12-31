"""Loopback resolver lifetime when a UDP peer stops listening."""
import errno
import socket
import unittest
from unittest.mock import Mock, patch

from curl_cffi import CurlOpt

from src.shared.encrypted_dns import _exchange, _Resolver, encrypted_dns, resolver_endpoint


class ResolverTests(unittest.TestCase):
    def test_failed_connection_suppresses_immediate_retries_then_recovers(self):
        query = b"\x00\x01\x01\x00\x00\x01" + bytes(6) + b"\x06origin\x07invalid\0\0\1\0\1"
        peer = ("127.0.0.1", 51000)
        failure = query[:2] + b"\x81\x82" + query[4:]
        success = query[:2] + b"\x81\x80" + query[4:]
        with (patch("src.shared.encrypted_dns.socket.socket") as make_socket,
              patch("src.shared.encrypted_dns._slots"),
              patch("src.shared.encrypted_dns.time") as clock,
              patch("src.shared.encrypted_dns._exchange", side_effect=[OSError(), success]) as exchange):
            sock = make_socket.return_value
            sock.getsockname.return_value = peer
            resolver = _Resolver(None, None, "origin.invalid", False, None, "prefer")
            resolver.users = 1
            sock.fileno.return_value = 1
            for now in (1.0, 1.01, 1.1, 1.3):
                clock.monotonic.return_value = now
                resolver.reply(query, peer)
            self.assertEqual(exchange.call_count, 2)
            self.assertEqual([call.args[0] for call in sock.sendto.call_args_list],
                             [failure, failure, failure, success])

    def test_doh_passes_the_ca_path_only_through_the_native_option(self):
        query = b"\x00\x01\x01\x00\x00\x01" + bytes(6) + b"\x06origin\x07invalid\0\0\1\0\1"
        answer = query[:2] + b"\x81\x80" + query[4:]
        with (patch("src.shared.encrypted_dns.certifi.where", return_value="証明書.pem"),
              patch("src.shared.encrypted_dns.curl_ca_path", return_value=b"CERT~1.PEM") as encode,
              patch("src.shared.encrypted_dns.requests.Session") as session):
            send = session.return_value.__enter__.return_value.post
            send.return_value = Mock(status_code=200, headers={"content-type": "application/dns-message"}, content=answer)
            self.assertEqual(_exchange(query, resolver_endpoint("https://127.0.0.1/query"), None), answer)
            send.return_value.content = answer.replace(b"origin", b"others")
            with self.assertRaises(OSError):
                _exchange(query, resolver_endpoint("https://127.0.0.1/query"), None)
            encode.assert_called_with("証明書.pem")
            options = session.call_args.kwargs
            self.assertIs(options["verify"], True)
            self.assertFalse(options["trust_env"])
            self.assertEqual(options["curl_options"][CurlOpt.CAINFO], b"CERT~1.PEM")

    def test_failed_listener_setup_closes_socket(self):
        for stage in ("bind", "settimeout", "getsockname", "start"):
            with (self.subTest(stage=stage),
                  patch("src.shared.encrypted_dns.socket.socket") as make_socket,
                  patch("src.shared.encrypted_dns.threading.Thread.start") as start):
                sock = make_socket.return_value
                sock.getsockname.return_value = ("127.0.0.1", 51000)
                failure = RuntimeError("thread unavailable") if stage == "start" else OSError(stage)
                step = start if stage == "start" else getattr(sock, stage)
                step.side_effect = failure
                with self.assertRaises(type(failure)) as caught:
                    with encrypted_dns("https://127.0.0.1/query", None, "gateway.invalid"):
                        self.fail("An unavailable resolver cannot be used")
                self.assertIs(caught.exception, failure)
                sock.close.assert_called_once_with()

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
