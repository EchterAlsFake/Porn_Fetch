# Network privacy in Porn Fetch

Your network can learn which sites you visit from DNS lookups, TLS handshakes
and unencrypted proxy requests. The best setting for you depends on who you
trust and whether downloads should stop when a site lacks support. IP
addresses, traffic volume and timing can still identify a service. None of
these options protects a compromised device or guarantees anonymity.

## Upgrading from SNI obfuscation

Porn Fetch has removed Lite and the three Strict modes. A network that
reassembles the packets can still read the website name. If you had SNI
obfuscation enabled, Porn Fetch pauses network requests on startup. Choose
a connection and select **Continue** to save it. **Exit** leaves the decision
pending for next time. Inactive profiles keep their saved network choices.

**Use my usual connection** keeps your existing settings without fragmentation.
If you already use a proxy, required ECH or all-traffic Tor, the first option
names that route. Choosing Tor for all traffic keeps your existing media
preferences available for later. Setting up an HTTPS proxy turns on certificate
verification and turns off required ECH. When switching from all-traffic Tor
to required ECH or an HTTPS proxy, updates and licensing stay on Tor.

## Choosing a route

| Choice | What the local network can see | Limits |
| --- | --- | --- |
| Tor for all app traffic | A connection to Tor relays | Tor use can be recognized or blocked. Exits can see destinations. Large downloads consume shared bandwidth. |
| Trusted HTTPS proxy | The proxy address and usually its hostname | The proxy sees destinations. Use a provider you trust and keep certificate verification on. |
| Require ECH for media | DNS resolver, server IP and public TLS name | Requests to unsupported providers or CDNs fail. Even shared public names may identify a site. |
| Try ECH | Same as above when negotiated, otherwise the destination hostname | A site can support ECH on one domain and omit it on others. |
| HTTP or ordinary SOCKS proxy | Proxy connection, potentially the destination, credentials and inner ClientHello | Remote name resolution alone does not encrypt the proxy connection. |

Use **Tor → All app traffic** for providers without ECH if you need to hide
their names from your ISP and have no trusted encrypted tunnel. **Updates and
licensing only** leaves provider traffic on the normal media route. Neither mode
protects external browser links. The app cannot hide a login, cookies, payment
identity or information voluntarily submitted to a site.

Open **Settings → Privacy & network** on desktop or Android. In the CLI, open
**Settings → Network**. By default, Porn Fetch uses DNS over HTTPS and tries ECH for direct
media requests. A server that lacks ECH can still receive a cleartext name.
Set `service_transport` to `tor_all` for all traffic or `tor` for app services.
Use `require_ech` to block unsupported media requests. This option starts off.
For example, you can use a trusted HTTPS proxy for downloads and Tor for
updates and licensing. A proxy or Tor can see or influence the requests it
handles. Keep certificate verification enabled.

## Post-quantum key exchange

Open **Settings → Privacy & network → Post-quantum key exchange**. In the
CLI, use **Settings → Network** or pass `--pq-mode` for one batch run.

| Mode | CLI value | What happens on a new HTTPS connection |
| --- | --- | --- |
| Automatic | `auto` | Leave key exchange to the TLS library and browser profile. These can already offer hybrid groups. |
| Prefer (default) | `prefer` | Offer X25519MLKEM768 first and allow traditional groups for compatibility. The server may still choose one of those groups. |
| Strict | `strict` | Require verified TLS 1.3 and X25519MLKEM768. Stop before sending the HTTP request or DNS query if negotiation fails. |

[Hybrid key exchange](https://www.rfc-editor.org/rfc/rfc10024.html) combines
X25519 and ML-KEM-768 to help protect recorded traffic from future decryption.
Certificate signatures can still use RSA or ECDSA. The setting does not hide
DNS names, SNI or IP addresses. Use ECH or an appropriate route for that
separate concern. A failed handshake can still reveal the destination.

**Prefer** is the practical choice for most downloads. A website, thumbnail,
playlist and individual video segments can use different servers. In Strict,
even one incompatible server can prevent playback or a download. A thumbnail
may fail independently. **Check connection** tests a single destination.

Strict applies to app-managed external HTTPS including providers, media,
updates, normal license checks, reports, the PocketBase installer and remote Jellyfin.
It also applies to every locally initiated DNS over HTTPS connection, including
a configured media, update or licensing fallback. It requires encrypted DNS for local lookups even
when your saved toggle is off. Changing modes leaves saved resolvers alone.
Strict uses HTTP/1.1 or HTTP/2, ignores custom JA3 and always verifies
certificates. Changing into or out of Strict clears website sessions.
Switching out of Strict stops automatic restart of active downloads.

- An HTTPS proxy uses a separate TLS connection. In Prefer, the link to
  the proxy can use classical key exchange even when the destination uses
  hybrid TLS. Porn Fetch cannot enforce hybrid key exchange on the proxy
  connection. Strict blocks custom proxies and active environment proxies
  without retrying directly.
- Tor for all traffic still handles hostnames remotely. Strict requires
  hybrid TLS to HTTPS destinations inside Tor. It cannot change encryption
  between Tor relays. The built-in onion service uses no TLS, so Strict
  blocks onion updates and licensing without falling back to the public site.
- Local PocketBase, loopback Jellyfin and external browsers are outside this
  policy. A build without support for strict encrypted DNS stops local lookups.

## Preventing accidental direct connections

Enable **Require a protected connection** in the network settings. The CLI
setting is `require_protected_connection`. It starts off so existing direct
connections keep working. Choose Tor for all traffic, an explicit app proxy,
or a network interface. Local name lookups require encrypted DNS. An
IP-addressed proxy with remote DNS can work without a local resolver.
A proxy from the environment, ECH alone or Tor for updates alone cannot
satisfy this setting for media.

This switch enforces the route you choose. A plain HTTP or SOCKS proxy can
still expose the target name. Binding the Wi-Fi interface does not encrypt
your connection. Choose an HTTPS proxy, a trusted VPN interface or Tor if
those names must stay hidden on the local network.

When the protected route fails, external requests stop. Downloads can wait
and retry after a transient network failure, backing off from one to 30
seconds. You can stop a waiting download. Certificate errors, a missing Tor
binary and unsupported settings need attention. Turning off protection
while a transfer is waiting cancels its pending restart. In the GUI, a
change of route invalidates old connections. When protection is on, the
GUI also reacts to network changes and wake events it can detect.
Operating systems differ in the events they deliver. This control only
covers the app and cannot retract packets already sent.

On Android, Wi-Fi and mobile data can both stay connected. The app watches
the [default network](https://developer.android.com/develop/connectivity/network-ops/reading-network-state).
When it changes, Porn Fetch retires
the current Tor process and starts another on the next Tor request. With
**All app traffic** or **Require a protected connection**, interrupted
downloads can restart automatically. This can use mobile data if Android
switches to cellular. A direct download bound to Wi-Fi still requires Wi-Fi.
Tor uses the system route and ignores the app's interface setting.

Changing between direct, proxy and all-traffic Tor connections clears
website sessions. **Start a signed-out session** does this on demand.
Saved account details stay locked on the device. Fresh sessions rotate the
SOCKS credentials used to separate Tor streams. A different exit IP is
never guaranteed. Old or mismatched download checkpoints may contain
signed URLs. Porn Fetch keeps the affected partial files alongside the
original with an `.unverified-` suffix and starts those downloads again.

## One-time guest license check

If normal verification cannot reach the licensing service, the app offers
a one-time guest check. Choose **Not now** to dismiss it or **Review details**
to read what the check shares. You can also choose **Try a guest check** in
the license settings. Opening the notice and cancelling both leave your
usual route in place. Choosing **Verify once** lets the app use system DNS and direct
HTTPS to `licenses.pornfetch.to` and, if needed, `fallback.echteralsfake.me`.
Your system resolver can see the names. The servers you reach can see your
IP address, license key and installation ID. This can activate your device.

The guest session bypasses the app's Tor, proxy, interface, protected
connection and custom DNS settings. It verifies TLS certificates and uses
**Prefer** even if you normally require **Strict**. If you need those
protections for licensing, cancel and retry with **Refresh** later.
The session closes after the check. Downloads, updates and automatic
license checks keep your usual settings. See [license checks](LICENSING.md#premium-licenses)
for how long the signed permit lasts.

## Certificate checks and HTTPS

Public media, HLS segments, external Jellyfin notifications and installer
downloads require HTTPS. A redirect to HTTP stops the transfer. Local
PocketBase and loopback Jellyfin can use HTTP. The built-in onion service
routes use Tor's authenticated onion connections.

Keep certificate verification on. For an HTTPS proxy with a private
certificate authority, use **Import proxy certificate** in the proxy editor
or set `proxy_ca_file` in the CLI. Use a PEM file up to 256 KiB obtained
from the trusted operator. The GUI stores a copy of the public certificates.
The CLI reads the chosen file. The
[proxy CA setting](https://curl.se/libcurl/c/CURLOPT_PROXY_CAINFO.html)
applies only to the HTTPS proxy. It does not add a website authority or
change system trust. If Windows curl cannot open a certificate filename
and the volume has no short path for it, move the PEM file to a path
containing only ASCII characters and select it again.

**Turning off verification lets an intermediary read or replace downloads
and steal media cookies.** After a certificate failure, open **Review
certificate risks**, read the warning, wait 30 seconds, acknowledge the risk
and retry. The GUI requires a successful test and a separate save. In the
CLI, disable **Verify certificates** for the selected proxy and confirm
after the same wait. The CLI then tests that proxy against Cloudflare's
speed test endpoint. Declining or failing the test keeps verification on.
Older saved exceptions without this consent are reset on upgrade.

The proxy editor checks the address after a short pause. It requests a
256 KiB sample from Cloudflare through the proposed proxy. The test stops
oversized transfers and rejects redirects, HTML sign-in pages and incomplete
samples. Required ECH, Strict post-quantum mode and Tor for all app traffic
prevent custom proxy tests.

**Connection time** measures how long it took to connect to the proxy.
**Time to first byte** also includes the tunnel setup and the wait for the
server to respond. **Download speed** estimates throughput for this short
sample after the first byte arrives. **Proxy server IP** identifies the
server the app connected to. Websites may see a different exit address.

The saved exception applies to public media over that proxy. Account
clients, updates, licensing, reports, the connection check, all-traffic Tor
and required ECH retain certificate verification. Use **Restore certificate
checks** or change the proxy to remove the exception.

## What goes through the proxy

An explicit app proxy covers external provider and account requests, thumbnails,
downloads, updates, licensing, optional error reports, external Jellyfin
notifications and the PocketBase installer. A broken proxy stops those requests.
These exceptions matter when choosing your settings.

- Tor takes priority for whichever requests you assign to it. In **All app
  traffic**, Tor connects to its relays independently of your proxy, interface
  and DNS settings. In **Updates and licensing only**, the other requests still
  use your usual connection.
- Local PocketBase and loopback Jellyfin requests stay local. Testing a new
  proxy uses that proxy for the test. The test is blocked in all-traffic Tor
  mode. External browser links and other apps use their own network settings.
- If a proxy has a hostname, Porn Fetch must find the proxy itself first.
  DNS over HTTPS uses a separate verified connection to the resolver. A proxy
  specified by IP with remote name resolution avoids this bootstrap lookup.
  For HTTPS, the certificate must be valid for that IP.

**Trust Environment** is off by default. When enabled without an explicit proxy,
curl can use environment settings such as `HTTPS_PROXY`, `ALL_PROXY` and
`NO_PROXY`, and the client can use environment CA bundles. A matching
`NO_PROXY` entry or a missing proxy for a protocol can result in a direct
connection. Use an explicit app proxy if you require a proxy even in those
cases. Tor and explicit app proxies ignore environment proxy exclusions.
**Require ECH** uses a direct media connection and also
ignores environment proxies for media.

**Network interface** selects the outbound device or source IP for app
connections including the proxy and encrypted DNS. An unavailable binding
can stop requests. [curl's interface support](https://curl.se/libcurl/c/CURLOPT_INTERFACE.html)
varies by platform. On Windows, use a specific local IP address. Wildcard
addresses such as `0.0.0.0` and `::` leave the adapter choice to the OS
and are rejected. This setting does not bind an external Tor process or
the system resolver.

## DNS over HTTPS

With DNS over HTTPS enabled, the resolver can read the questions and the
network can see a connection to the resolver. On builds with c-ares, Porn
Fetch sends ordinary DNS messages to a temporary listener on the device's
loopback interface. The listener forwards queries over verified HTTPS. A
local process with packet capture privileges can read the loopback messages.
With Strict and required ECH both off, disabling encrypted DNS allows
system DNS where local resolution is needed.

The GUI and CLI use [Applied Privacy](https://applied-privacy.net/services/dns/)
at `https://doh.applied-privacy.net/query` by default, with no fallback.
Missing settings use the same defaults on every installation. If your old
profile relied on Mullvad and Quad9 without storing either address, you now
use Applied Privacy alone. Each saved address and on/off choice is respected.

In **Settings → Privacy & network**, choose **Primary DNS server** and
optionally **Fallback DNS server**. Without a fallback, an unavailable
resolver stops the lookup. Update and license checks can retry a local DNS
failure through the configured backup. In the CLI, choose
**Settings → Network → DNS over HTTPS provider**.

In December 2026 tests, Applied Privacy, Cloudflare, Google and unfiltered
AdGuard accepted hybrid key exchange. Mullvad and Quad9
used traditional X25519 on the tested routes. Support can vary with time
and location. If Strict blocks resolution, check the selected primary and
fallback independently. Media, updates and normal license requests can use your
configured encrypted fallback when local name resolution fails.

Use a built-in resolver, a supported HTTPS endpoint with a literal IP, or
append a trusted bootstrap IP to a custom resolver URL. For example,
`https://resolver.example/dns-query#192.0.2.1` uses a documentation address.
Replace both the hostname and address with your operator's values. The name
still has to match the TLS certificate. A missing bootstrap, invalid
certificate or unavailable resolver stops resolution unless an encrypted
fallback is configured and succeeds. There is no automatic system DNS retry.

The Android recipe uses a [TLS context callback](https://curl.se/libcurl/c/CURLOPT_SSL_CTX_FUNCTION.html)
to require TLS 1.3 and the hybrid group on both the main request and the
internal DNS requests. The pinned curl version does not pass its minimum
TLS version to internal DNS connections automatically. Older threaded builds
without this callback block local encrypted lookups in Strict.

The Android curl build uses a different resolver. When a local lookup is
necessary it uses [curl's built-in DoH](https://curl.se/libcurl/c/CURLOPT_DOH_URL.html)
with a [pinned resolver address](https://curl.se/libcurl/c/CURLOPT_RESOLVE.html).
On this build and others without c-ares, encrypted lookups stop if you
select a network interface, a SOCKS4 or SOCKS5 proxy with local DNS, or
environment proxies that curl cannot safely isolate. Use Tor for all app
traffic or configure an HTTPS or SOCKS5h proxy by IP to avoid those lookups.
For environment proxies, only trusted numeric gateways with remote DNS
are compatible. Plain SOCKS still exposes the hostname on the link to the
gateway.

## Check your connection

**Check connection** makes a live request only when you choose it. It uses
a fresh session without your provider cookies, verifies certificates and
displays a short result without your IP address. The contacted service can
see the address that reaches it. The check uses these destinations.

- Direct and proxy routes contact [Cloudflare](https://crypto.cloudflare.com/cdn-cgi/trace).
  Porn Fetch checks whether curl used a proxy, how Cloudflare received the
  TLS name and whether Cloudflare reported X25519MLKEM768. A cleartext name
  *inside* an HTTPS proxy tunnel is visible at the proxy. The tunnel still encrypts it on the link from you to the proxy.
- With Tor for updates and licensing, the check also requests public update
  metadata from the Porn Fetch onion service unless Strict blocks it.
- With Tor for all traffic, the [Tor Project](https://check.torproject.org/api/ip)
  reports whether it saw a Tor exit on a media request.

Each result covers that connection only. A video host, redirect or CDN can
behave differently. To test what a local observer sees, follow the
[packet capture procedure](../src/tests/manual/NETWORK_PRIVACY.md).

## Transport design

1. The GUI and CLI supply the same runtime options to the shared media client.
   Enforce them at the curl session boundary, including direct stream calls,
   retry sessions, creator scans, redirects, range probes, thumbnails and HLS.
   A route change revokes active media requests and their queued retries.
   The GUI renews provider metadata before an automatic restart.
2. All-traffic Tor takes precedence. Start the private client on demand, require
   authenticated control status and a loopback SOCKS listener, and pass hostnames
   over SOCKS5h. Disable local DoH, custom proxies, interface binding, environment
   bypasses and QUIC. Keep certificate verification. Failure stops the request.
   The Tor client refuses unsafe local DNS through
   [SafeSocks](https://support.torproject.org/little-t-tor/troubleshooting/check-for-leaks/).
   Each provider client uses random SOCKS credentials for circuit isolation.
   Retries and ranges share that client's credentials. This does not isolate
   separate accounts on a website if they share the same client or cookies.
   The service client uses a fixed allowlist of onion routes for updates and
   licensing. Local PocketBase traffic stays on the device.
3. HTTP, HTTPS, SOCKS4a and SOCKS5h proxies receive the target hostname
   directly. For these explicit proxies, local DNS settings apply only to
   the proxy's own name and the app disables ECH for the target. SOCKS4
   and SOCKS5 can require local target lookups. Where available, the app uses
   [curl with c-ares](https://curl.se/libcurl/c/CURLOPT_DNS_SERVERS.html)
   for local A, AAAA and HTTPS queries. The separate HTTPS client connects
   to numeric resolver addresses, disables redirects, and applies the same
   interface binding. This avoids [curl's nested DoH requests](https://curl.se/libcurl/c/CURLOPT_DOH_URL.html)
   inheriting a different set of options or bootstrapping via system DNS.
4. Required ECH uses verified HTTPS, encrypted DNS, curl's hard ECH mode and
   HTTPS-only redirects. The client follows GET and HEAD redirects one hop at
   a time and reapplies ECH on every connection. It refuses to replay a request
   body automatically. Required ECH disallows an explicit proxy for media.
   All-traffic Tor supersedes it. Optional ECH can connect without encryption
   of the name.
5. During MP4 and HLS downloads, a redirect or segment on another origin uses
   a separate session without the original cookies or authorization headers.
   Range requests keep their byte offsets and validators. A server that needs
   the original site's credentials may refuse the transfer. Media redirects
   from HTTPS to HTTP stop the download.

## Platform scope

The same media client and route checks run on Linux, Windows, macOS,
Android and iOS. They operate inside the app without administrator access, packet
drivers or changes to the system trust store.

| Platform | Deployment and limits |
| --- | --- |
| Linux | Use the bundled Tor client or stage a runtime for a [source checkout](FOR_DEVELOPERS.md#networking-and-tor). |
| Windows | The app starts the bundled Tor client. Local security policy can prevent it from running. |
| macOS | The app uses its packaged client. It does not configure a system [Network Extension](https://developer.apple.com/documentation/NetworkExtension/NEPacketTunnelProvider). |
| Android | [Native Tor](ANDROID.md) runs from the app’s library directory. Android can suspend background work. Other apps use their own routes. |
| iOS | The [device IPA](iOS.md) uses curl with c-ares for encrypted DNS. An embedded Tor client handles requests assigned to Tor. Keep the app in the foreground during transfers. |

ECH depends on the TLS backend, resolver and server on every platform.
These are architectural capabilities. Test a release on each native target
before making platform-specific privacy claims.

The built-in bootstrap addresses support IPv4 and IPv6. Check updates against
the operator lists for [Applied Privacy](https://applied-privacy.net/services/dns/),
[Mullvad](https://mullvad.net/en/help/dns-over-https-and-dns-over-tls),
[Quad9](https://docs.quad9.net/services/),
[Cloudflare](https://developers.cloudflare.com/1.1.1.1/setup/#1111-for-families),
[AdGuard](https://adguard-dns.io/kb/general/dns-providers/) and
[Google](https://developers.google.com/speed/public-dns/docs/using).
When the kernel has only an IPv6 route, the app configures
[Tor's client IP family](https://manpages.debian.org/unstable/tor/tor.1.en.html)
for the connection to the first relay. A route does not guarantee reachability.

## Why these choices

[TLS ECH](https://www.rfc-editor.org/rfc/rfc9849.html) encrypts the inner
ClientHello. [DNS HTTPS records](https://www.rfc-editor.org/rfc/rfc9848.html)
provide public configurations. A GREASE offer alone proves nothing about server
acceptance. [curl's ECH support](https://curl.se/libcurl/c/CURLOPT_ECH.html)
is experimental. [DoH](https://curl.se/libcurl/c/CURLOPT_DOH_URL.html)
and DNS over TLS protect queries on the access link. [Oblivious DoH](https://www.rfc-editor.org/rfc/rfc9230.html)
can separate the resolver from the client address. None encrypts a later
plaintext SNI. TLS 1.3 alone still sends a ClientHello. An observer can derive
[QUIC Initial keys](https://www.rfc-editor.org/rfc/rfc9001.html#section-7),
so switching to HTTP/3 does not solve this.

Omitting SNI breaks many virtual hosts. Replacing it with an unrelated name
can break certificate checks or routing. Neither is used. A system VPN or
[encrypted proxy](https://everything.curl.dev/transfers/conn/proxies.html)
moves trust to an intermediary. [Tor](https://support.torproject.org/about-tor/how-tor-works/overview/)
distributes trust but cannot eliminate [traffic correlation](https://support.torproject.org/about-tor/security/attacks-on-onion-routing/).
Tor bridges and pluggable transports concern access to Tor itself and are
outside the bundled client's configuration.

[CONNECT-UDP](https://www.rfc-editor.org/rfc/rfc9298.html) and
[CONNECT-IP](https://www.rfc-editor.org/rfc/rfc9484.html) can carry traffic
to a cooperating proxy. They require a separate client and relay deployment.
[Oblivious HTTP](https://www.rfc-editor.org/rfc/rfc9458.html) requires a
compatible gateway and message format. It cannot transparently replace
ordinary provider sessions, cookies and streaming video. Porn Fetch does
not operate a new relay or send a user's media requests to a shared gateway
by default.

## Verification

The [network test procedure](../src/tests/manual/NETWORK_PRIVACY.md) covers the
opt-in provider and MP4 checks, a positive control for packet capture, real
ECH negotiation, Tor exit verification and testing against a stateful firewall.
