"""Offline Linux firewall and capture test. Only run inside a fresh network namespace."""
import asyncio
import json
import signal
import socket
import subprocess
from urllib.parse import urlsplit

from curl_cffi import CurlError

from src.shared.tor_transport import MediaCore
from src.tests.integration.test_network_routes import NetworkRoutes
from src.tests.manual.inspect_privacy_capture import inspect

SOURCE = "192.0.2.77"


def run(*args, **kwargs):
    return subprocess.run(args, check=True, text=True, capture_output=True, **kwargs).stdout


class NetworkNamespace(NetworkRoutes):
    assert_isolated = False

    async def proxy(self, reader, writer):
        self.peers.append(writer.get_extra_info("peername")[0])
        await super().proxy(reader, writer)

    async def test_firewall(self):
        # A fresh namespace contains only a down loopback device. Refuse to
        # modify any existing network, including one with no external links.
        links = json.loads(run("ip", "-j", "link", "show"))
        if len(links) != 1 or links[0]["ifname"] != "lo" or "UP" not in links[0]["flags"] or not self.assert_isolated:
            self.fail("Use the module entry point in a new network namespace")
        self.peers = []
        run("ip", "link", "add", "pf-test", "type", "dummy")
        run("ip", "addr", "add", SOURCE + "/32", "dev", "pf-test")
        run("ip", "link", "set", "pf-test", "up")
        run("ip", "route", "add", "default", "dev", "pf-test")
        run("nft", "-f", "-", input="""
table inet pf_test {
    counter leaks {}
    chain output {
        type filter hook output priority filter; policy drop;
        meta l4proto { tcp, udp } th dport 53 counter name leaks reject
        oifname "lo" accept
        counter name leaks reject
    }
}
""")
        # A control datagram verifies that the reject rule is active.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as control:
            try:
                control.sendto(b"control", ("192.0.2.1", 53))
            except PermissionError:
                pass  # Some kernels report the reject to the sender immediately.
        self.assertIn("packets 1 ", run("nft", "list", "counter", "inet", "pf_test", "leaks"))
        run("nft", "reset", "counter", "inet", "pf_test", "leaks")

        port = urlsplit(self.https_proxy).port
        capture = self.folder / "link.pcap"
        # Exclude the fixture's own upstream connection to its TLS origin.
        process = subprocess.Popen(
            ["tcpdump", "--immediate-mode", "-Z", "root", "-U", "-n", "-i", "lo", "-w", str(capture),
             f"tcp port {port} or port 53 or udp port 443"], stderr=subprocess.PIPE, text=True)
        try:
            async with asyncio.timeout(10):
                while line := await asyncio.to_thread(process.stderr.readline):
                    if "listening on" in line:
                        break
                else:
                    self.fail("tcpdump did not start")
            self.settings.proxy = self.https_proxy
            self.settings.interface = SOURCE
            self.settings.require_protected_connection = True
            await self.exercise_routes()
            self.assertEqual(self.peers, [SOURCE] * 10)
            run("ip", "link", "del", "pf-test")
            async with MediaCore(self.settings.to_runtime_config()) as media:
                with self.assertRaises(CurlError):
                    await media.session.get(self.domain + "/after-disconnect", timeout=2)
            self.assertEqual(len(self.peers), 10)
            self.assertEqual(len(self.targets), 10)
            self.assertIn("packets 0 ", run("nft", "list", "counter", "inet", "pf_test", "leaks"))
            await asyncio.sleep(.2)
        finally:
            process.send_signal(signal.SIGINT)
            _, stderr = process.communicate(timeout=5)
        self.assertEqual(process.returncode, 0, stderr)
        visible, _, _, dns, quic, http = inspect(capture, {"origin.invalid"}, port)
        self.assertFalse(visible or dns or quic or http)


if __name__ == "__main__":
    import unittest

    if [link["ifname"] for link in json.loads(run("ip", "-j", "link", "show"))] != ["lo"] or run("nft", "list", "tables"):
        raise SystemExit("Use unshare with a fresh, empty network namespace")
    if "UP" in json.loads(run("ip", "-j", "link", "show"))[0]["flags"]:
        raise SystemExit("Expected a fresh namespace with loopback down")
    run("ip", "link", "set", "lo", "up")
    NetworkNamespace.assert_isolated = True
    unittest.main(argv=["network_namespace", "NetworkNamespace.test_firewall"])
