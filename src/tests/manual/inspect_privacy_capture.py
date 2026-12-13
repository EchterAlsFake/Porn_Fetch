"""Check an isolated network_privacy smoke capture without printing IPs or packet contents."""
from __future__ import annotations

import argparse
import collections
import subprocess
from pathlib import Path

PROVIDER = "www.redgifs.com"
VIDEO = "interactive-examples.mdn.mozilla.net"
TRACE = "crypto.cloudflare.com"
SITES = {PROVIDER, VIDEO, TRACE, "check.torproject.org", "api.pornfetch.to", ".onion"}


def inspect(path: Path, targets: set[str], tls_port: int | None):
    command = ["tshark", "-n", "-2", "-r", str(path), "-o", "tcp.reassemble_out_of_order:TRUE"]
    if tls_port:
        command.extend(["-d", f"tcp.port=={tls_port},tls"])
    command.extend(["-T", "fields"])
    for field in ("tcp.stream", "tcp.srcport", "tcp.seq", "tcp.payload", "dns.qry.name",
                  "tls.handshake.extensions_server_name", "tls.handshake.type", "quic.version", "http.request.method"):
        command.extend(["-e", field])

    names, queries, visible = set(), set(), set()
    streams = collections.defaultdict(dict)
    packets = hellos = dns = quic = http = 0
    # Small, controlled captures only. Also check the bytes of each direction
    # in sequence order, including unrecognized CONNECT and SOCKS exchanges.
    with subprocess.Popen(command, stdout=subprocess.PIPE, text=True) as process:
        assert process.stdout is not None
        for line in process.stdout:
            stream, port, seq, payload, query, server, hello, version, method = line.rstrip("\n").split("\t")
            packets += 1
            hellos += "1" in hello.split(",")
            dns += bool(query)
            quic += bool(version)
            http += bool(method)
            names.update(server.lower().split(","))
            queries.update(query.lower().split(","))
            visible.update(name for name in targets if name in server.lower() or name in query.lower())
            if payload:
                streams[stream, port][int(seq)] = bytes.fromhex(payload.replace(":", ""))
        if process.wait():
            raise SystemExit("TShark could not read the capture")
    for parts in streams.values():
        data = b"".join(parts[index] for index in sorted(parts)).lower()
        visible.update(name for name in targets if name.encode("ascii") in data)
    print(f"{packets} packets, {hellos} ClientHellos, {dns} DNS, {quic} QUIC, {http} HTTP, "
          f"{len(visible)} visible test names")
    if not packets or not hellos:
        raise SystemExit("Inconclusive capture. Check the interface, TLS port and capture timing.")
    return visible, names, queries, dns, quic, http


def require_hybrid(path: Path):
    # A ClientHello only advertises capabilities. Inspect the selected group on
    # every observed TLS stream, including the independent resolver connections.
    command = ["tshark", "-n", "-2", "-r", str(path), "-o", "tcp.reassemble_out_of_order:TRUE",
               "-Y", "tls.handshake.type == 1 || tls.handshake.type == 2", "-T", "fields",
               "-e", "tcp.stream", "-e", "tls.handshake.type",
               "-e", "tls.handshake.extensions.supported_version", "-e", "tls.handshake.extensions_key_share_group"]
    client, server = set(), set()
    for line in subprocess.check_output(command, text=True).splitlines():
        stream, kind, version, group = line.split("\t")
        if kind == "1":
            client.add(stream)
        elif kind == "2" and version == "0x0304" and group == "4588":
            server.add(stream)
        else:
            raise SystemExit("A handshake did not confirm TLS 1.3 and X25519MLKEM768.")
    if not client or server != client:
        raise SystemExit("Inconclusive capture. Missing a ClientHello or ServerHello.")
    print(f"Confirmed TLS 1.3 and X25519MLKEM768 on {len(server)} observed TLS streams.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("route", choices=("direct", "dns-control", "ech", "https", "environment", "tor"))
    parser.add_argument("capture", type=Path)
    parser.add_argument("--tls-port", type=int, help="HTTPS proxy port if different from 443")
    parser.add_argument("--require-hybrid", action="store_true", help="check the server's selected group on direct TLS streams")
    args = parser.parse_args()
    if args.require_hybrid:
        if args.route not in ("direct", "ech"):
            parser.error("Use --require-hybrid on direct or ECH captures where the TLS handshakes are observable")
        require_hybrid(args.capture)
    visible, sni, queries, dns, quic, http = inspect(args.capture, SITES, args.tls_port)
    if args.route == "dns-control":
        if TRACE not in queries:
            raise SystemExit("Inconclusive DNS control. Use a fresh namespace with a plain DNS server.")
        print("Control confirmed. The test resolver query was readable.")
    elif args.route == "direct":
        if not {PROVIDER, VIDEO}.issubset(sni):
            raise SystemExit("Inconclusive control. TShark must recover both test names.")
        if dns or quic or http:
            raise SystemExit("Unexpected DNS, QUIC or HTTP on the direct DoH control.")
        print("Control confirmed. Both test names were readable in SNI.")
    elif visible or dns or quic or http:
        raise SystemExit("Unexpected exposure or traffic. Inspect the isolated capture locally.")
    else:
        print("No target names or unexpected protocols detected. Also verify the origin and download results.")


if __name__ == "__main__":
    main()
