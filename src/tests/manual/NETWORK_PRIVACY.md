# Verifying network privacy

Use the [route and platform guide](../../../docs/NETWORK_PRIVACY.md) to choose
a mode. Test outside the client, on a dedicated VM or isolated network
namespace. Keep captures separate for each route. A successful download
by itself proves only connectivity.

Start with the offline suite. It runs local TLS origins, HTTP and HTTPS CONNECT
proxies, SOCKS5 and an HTTPS DNS resolver. Requests cover media and HLS,
licensing, verified updates, installation, test-only reports, Jellyfin and the
connection check. All credentials and reporting payloads are synthetic.

```sh
.venv/bin/python -m unittest src.tests.integration.test_network_routes \
  src.tests.unit.test_post_quantum src.tests.unit.test_local_database_route src.tests.unit.test_media_routing
```

On Linux, the additional offline firewall test requires iproute2, nftables,
tcpdump and TShark. It refuses to modify a network with existing interfaces
or rules. Run it in a fresh user and network namespace from the checkout.

    LC_ALL=C unshare -Urn .venv/bin/python -m src.tests.manual.network_namespace

The test verifies its DNS reject counter with a control packet, then checks
that ten client requests reach the TLS proxy from a temporary source IP.
Removing that interface must stop the next request. The proxy capture must
show ClientHellos without the origin name, clear DNS, HTTP or QUIC. The
temporary capture is removed on exit. Linux CI runs this check on an
isolated runner. Desktop builds also run the TLS and consent suites on
their native Python and curl libraries before packaging.

The opt-in smoke test uses fresh CLI settings, a provider client, a HEAD request
to the public RedGIFs robots file and a ranged download of MDN's CC0 flower
clip. It compares all 1,128,375 bytes by SHA-256. The Tor variant first checks
the Tor Project exit API and reads public update metadata over the onion
service. It uses a temporary Tor data directory. The ECH variant asks an
ECH-capable origin to confirm encryption. It does not download the MP4.
These are real network requests. The direct control explicitly turns off ECH
to expose the test names while keeping DNS encrypted. The separate
`dns-control` sends a request to Cloudflare with encrypted DNS disabled in
the app. Run the controls only where that exposure is acceptable.

### Verify hybrid TLS

Run the following checks on each supported desktop OS with its release Python
and curl library. The direct run deliberately leaves ECH off for comparison.
Use a fresh capture for each run. A successful Strict run must print
`kex=X25519MLKEM768` and the direct and Tor downloads must match the reference
hash. Inside Tor, Strict blocks the non-TLS onion service. The network capture
cannot show the key exchange with the destination through a Tor circuit.

```sh
python -m src.tests.smoke.network_privacy direct --pq-mode strict
python -m src.tests.smoke.network_privacy ech --pq-mode strict
python -m src.tests.smoke.network_privacy tor --pq-mode strict
```

On Linux the following isolated check verifies each observed TLS stream,
including the DNS resolver. Require TLS 1.3 and the server's selected group
4588, even when the browser profile already offers the same group by default.
Repeat the capture with `auto` and `prefer` to see which connections use the
traditional group 29. Neither mode guarantees a specific negotiation.

```sh
umask 077
captures=$(mktemp -d)
pasta --config-net -t none -u none -p "$captures/strict.pcap" -- \
  .venv/bin/python -m src.tests.smoke.network_privacy direct --pq-mode strict
.venv/bin/python src/tests/manual/inspect_privacy_capture.py direct \
  "$captures/strict.pcap" --require-hybrid
```

### Compare routing modes

On Linux, install TShark and pasta, then
[stage Tor](../../../docs/FOR_DEVELOPERS.md#networking-and-tor). From the
checkout, run one route at a time in its own network namespace.

```sh
umask 077
captures=$(mktemp -d)
for mode in dns-control direct ech tor
do
  NO_PROXY='*' no_proxy='*' pasta --config-net -t none -u none \
    -p "$captures/$mode.pcap" -- \
    .venv/bin/python -m src.tests.smoke.network_privacy "$mode" || break
  .venv/bin/python src/tests/manual/inspect_privacy_capture.py \
    "$mode" "$captures/$mode.pcap" || break
done
```

For `https`, set `PORNFETCH_TEST_HTTPS_PROXY` to an HTTPS
CONNECT gateway you control. Restrict its destinations to the test hosts
on port 443. Use a valid proxy certificate. For a private CA, set
`SSL_CERT_FILE` to a test-only trust bundle. An IP literal with a matching
certificate keeps the proxy hostname out of the capture. Pass the checker
`--tls-port PORT` if needed. The checker expects a clean capture with no
other traffic. A proxy hostname lookup or unrelated OS traffic requires
manual attribution. Do not disable certificate verification.

### Trust, DNS and binding checks

- Set `HTTPS_PROXY` and `ALL_PROXY` to an unreachable loopback port and clear
  their lowercase equivalents and both spellings of `NO_PROXY`. The `direct`
  route ignores those proxies. For `https`, set `NO_PROXY=*` as well. The
  explicit proxy must still receive the connections. Stop the proxy and
  verify the transfer fails without sending packets to the origins.
- For `environment`, set `HTTPS_PROXY` to the controlled HTTPS gateway, clear
  lowercase `https_proxy` and both spellings of `NO_PROXY`, and run the same
  capture and checker. The proxy must see the provider and MP4 requests.
  The offline suite also checks the intentional direct route for matching
  exclusions when Trust Environment is on.
- In a disposable network namespace, use an IP-addressed proxy outside the
  namespace. Allow loopback and that IP and TCP port only. Count and reject
  other outbound TCP and UDP with nftables. Verify a separate direct TCP
  control increments the rejection counter. Record the counter again after
  each proxy run. Successful transfers must add zero rejections. Never apply
  the test rules to the host firewall.
- For a separate Tor test, enable connection tracking before starting the
  app's test client. Once Tor has bootstrapped, allow loopback and existing
  connections only. Check that the firewall blocks a new direct connection.
  Then run the onion, exit and download checks on that same Tor instance.
  Count new TCP SYNs, UDP and other TCP packets separately. A firewall
  counter covers both the app and Tor. In a separate test with synthetic
  data, use `strace -ff` on the test process and its children to match
  `connect` calls to the executable and the firewall's rejected destinations.
  Tor may open additional connections, including while the app is idle.
  Keep the traces private and delete them together with the captures.
- Check the `dns-control` capture for a DNS question for
  `crypto.cloudflare.com`. A cache or an encrypted system resolver can make
  this control inconclusive. The other captures must contain no DNS on the
  external interface, including queries for the resolver itself. Inspect UDP
  and TCP ports 53 and 853, mDNS and LLMNR too. The temporary loopback DNS
  adapter on c-ares builds is visible in a separate capture on `lo`. Tor uses an
  unusable app resolver, proxy and interface to prove it is independent.
- Give pasta a named device with `-I pfout`. Run the `ech` test with
  `--interface pfout` and then use that interface's IP address. Repeat with
  loopback, a missing device and a down dummy interface. Require confirmed
  ECH in both positive cases. For the negative cases check for failure and
  zero outbound TCP SYNs, DNS or QUIC on the external interface. An empty
  negative capture is useful only after a working positive control.

### Android

Use a disposable emulator or a dedicated test phone. Run the packaged client
as its ordinary app UID. On a rooted phone, capture outbound packets for that
UID on both IPv4 and IPv6 and check the active interface separately for DNS
queries from Android's resolver. Keep loopback separate. For example, Tor's
local SOCKS connection carries destination names that should never appear on
the external interface. Some emulators capture only the cellular interface.
In that case disable Wi-Fi on the disposable emulator.

With encrypted DNS off, look up a fresh test name and confirm that the
capture shows the query. Verify a plaintext SNI control with ECH off. Repeat
with encrypted DNS on, including an unreachable resolver. With required ECH,
test a working site and a site without ECH. On the latter a TCP connection
can open, but the client must withhold the destination ClientHello. A generic
TLS error alone cannot identify which protection stopped the handshake.

Check the resolver's own hostname as well as the target hostnames. Test
required ECH, an unavailable resolver, a bad interface, explicit and trusted
environment proxies, and Tor for all app traffic. On the threaded curl build
an interface with a required local encrypted lookup should fail before any
resolver traffic. A remote-DNS HTTPS proxy specified by IP can be used to
exercise a successful interface binding.

On a phone with an approved mobile data budget, start a small, throttled
download through an HTTPS proxy with protection enabled. Switch from Wi-Fi
to mobile data and back, starting each switch while bytes are still arriving.
Check the active default network in `adb shell dumpsys connectivity` because
both transports may remain available. Confirm that the old session refuses
new requests, the queue resolves the source again and the completed file
matches its expected digest. Repeat with Tor for all traffic. Verify that
the previous Tor process exits and the replacement connects via Tor.
Check that a Wi-Fi-bound request fails while only mobile data works.
Restore the original connectivity settings.

On an unrooted device, a debuggable build may support tracing the app's
socket calls under its own UID. Check for Android resolver connections
with a positive control and compare against test server logs. This cannot
show the ClientHello on the wire or rule out DNS from other processes.

For packet evidence without root, use `adb reverse` to connect the app to
dedicated test ports on the development host. Capture only those ports.
Compare the same request through an HTTP proxy and an HTTPS proxy. On the
client side, the HTTP control should expose the destination in CONNECT and
SNI. Check that the HTTPS proxy hides both and that the origin still gets
the request. Keep the proxy's outbound connection separate when inspecting
the capture. These forwarded streams cannot establish what else left the
phone over Wi-Fi or mobile data.

Rebuild the Android curl_cffi recipe after a patch change. The APK checker
looks for `pf_require_hybrid_tls` in the native wrapper and Python binding.
Confirm the function is available at runtime. In Strict test a local
resolver and origin that both accept X25519MLKEM768 with a test CA. Replace
the resolver with a TLS 1.2 RSA-only endpoint, then TLS 1.3 with X25519 only.
Neither should receive a DNS query. With hybrid DNS restored, a classical-only
origin should receive no HTTP request. Repeat with Prefer to validate the
test endpoints. Check the actual DNS query count on the resolver because
a successful origin handshake alone cannot prove how DNS was protected.

### iOS

Use the [device IPA](../../../docs/iOS.md) on a paired test phone. Keep the
app in the foreground. Capture Wi-Fi traffic over USB with the device's
packet capture service. Use device timestamps to match packets to requests.
Include the app's flows and DNS questions for the test names even when the
OS attributes them to another process. Use test server logs for loopback
connections that the device capture omits.

1. Run the DNS control before and after the protected tests. If the first
   lookup fails while a Local Network prompt is open, record that failure
   separately and repeat the control after responding. Verify that the
   capture shows the expected DNS question and clear SNI.
2. With encrypted DNS on, start a fresh media client and repeat the download
   in Prefer and Strict. On a working keep-alive resolver, A, AAAA and HTTPS
   queries for one host should share a TLS connection. Check the resolver
   and origin handshakes independently. Confirm the download digest.
3. Check required ECH against both a supporting site and an unsupported
   site. The latter must fail without exposing the target name. Repeat the
   interface tests with Wi-Fi, loopback and a missing interface.
4. Test media and service requests through a controlled proxy. Verify its
   logs and stop it to check for direct retries.
5. Select Tor for all traffic with unused proxy, interface and DNS settings.
   Confirm the exit with the Tor Project, verify the downloaded clip by hash
   and fetch public update metadata over the onion route. Repeat in Strict.
   The non-TLS onion request must fail and the HTTPS test origin must report
   hybrid key exchange. Inspect the external interface for target hostnames,
   local DNS, direct connections and unexpected resolver traffic.
6. Interrupt startup, toggle Tor off and on and simulate a network change.
   Check that the old listener stops accepting connections, the next request
   uses Tor and a failed bootstrap never permits a direct retry. Repeat a
   transfer across an actual network change when a test device supports it.

### Reading the evidence

Keep the application result and capture together. A valid control must show
both test names in reassembled SNI. Protected tests must reach their intended
endpoints and show no target names in DNS, SNI or clear TCP bytes. An empty
capture, an unfinished handshake or a failed transfer is inconclusive. Keep
captures private and delete them after testing. Inspect individual fields with

```sh
tshark -n -2 -r "$captures/tor.pcap" -o tcp.reassemble_out_of_order:TRUE \
  -Y 'dns || quic || http.request || tls.handshake.type == 1' \
  -T fields -e dns.qry.name -e tls.handshake.extensions_server_name \
  -e http.request.method -e quic.version
```

For an active firewall check, run Suricata with its TLS parser and TCP stream
reassembly in inline IPS mode on the isolated link. Send both directions of
the non-loopback TCP stream through the same queue. Reject and count UDP 53,
443 and 853 and TCP 53 and 853. Use one test rule per hostname, for example

```text
drop tls any any -> any any (msg:"Test provider"; tls.sni; content:"www.redgifs.com"; nocase; endswith; sid:9000001; rev:1;)
drop tls any any -> any any (msg:"Test video"; tls.sni; content:"interactive-examples.mdn.mozilla.net"; nocase; endswith; sid:9000002; rev:1;)
```

Run a control before enabling the rules. With the rules active, require a
logged drop for the direct control. Test one rule at a time to let
the provider request proceed to the video. Repeat with the protected routes.
Check the IPS packet counters. An idle IPS cannot validate a route.
Check both successful transfers and a stopped proxy or unavailable Tor.
Neither protected route should retry directly.

### Required ECH and redirects

For a complete ECH download test, use two HTTPS origins you control, an HTTPS
DNS resolver that serves their A, AAAA and HTTPS records, and a separate public
name in the ECH configuration. Use a test trust bundle and keep verification
on. Configure the resolver by IP if you want to exclude its own hostname from
DNS. Inspect [server-side ECH status](https://docs.openssl.org/master/man3/SSL_set1_echstore/)
and the actual inner and outer names on each connection. Check the client
link separately with TShark and two inline rules for the private names.

1. With ECH published on both origins, redirect the MP4 probe to the second
   origin and verify every byte range. Add synthetic credentials to the first
   session and check that none reach the second server on either the probe
   or the subsequent requests.
2. Withhold the second origin's ECH record and use a fresh client. It must
   reject both a direct request to that origin and a redirect to it. Also
   try an HTTP redirect. Check the unfiltered capture and the IPS logs.
   A firewall drop here indicates a leak even when the download fails.
3. Use a playlist that refers to segments on a second origin. Compare the
   resulting bytes and check the second server for synthetic credentials.
   Delete the test keys, trust bundle and captures afterwards.
