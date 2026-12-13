"""DNS over HTTPS presets shared by the GUI and CLI."""

DEFAULT_DOH_ENDPOINT = "https://doh.applied-privacy.net/query"

DOH_PROVIDERS = {
    "Applied Privacy": DEFAULT_DOH_ENDPOINT,
    "Cloudflare": "https://cloudflare-dns.com/dns-query",
    "AdGuard (unfiltered)": "https://unfiltered.adguard-dns.com/dns-query",
    "Google": "https://dns.google/dns-query",
    "Mullvad": "https://dns.mullvad.net/dns-query",
    "Quad9": "https://dns.quad9.net/dns-query",
}
