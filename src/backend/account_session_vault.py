"""Save and reconstruct only a connected provider's HTTP session in a fresh client."""
from http.cookiejar import Cookie, CookieJar

from src.shared.account_capabilities import COOKIE_ACCOUNT_PROVIDERS
from src.shared.provider_accounts import connect_account_cookies, verify_account_session

HOSTS = {
    "beeg": "auth.beeg.com", "porntrex": "porntrex.com",
    "empflix": "empflix.com", "tnaflix": "tnaflix.com", "tube8": "tube8.com", "youjizz": "youjizz.com",
    "xnxx": "xnxx.com",
    "eporner": "eporner.com", "redgifs": "redgifs.com", "pornhub": "pornhub.com",
    "xhamster": "xhamster.com", "xvideos": "xvideos.com", "youporn": "youporn.com", "redtube": "redtube.com",
}
XV_TOKENS = {"session_token", "session_token_auth"}


def _belongs(domain, host):
    domain = domain.lstrip(".").lower()
    return domain == host or domain.endswith("." + host)


def snapshot(client, provider):
    host = HOSTS[provider]
    rows = []
    jar = client.account.copy_session_cookies() if provider in COOKIE_ACCOUNT_PROVIDERS else client.core.session.cookies.jar
    for cookie in jar:
        domain = cookie.domain
        if domain and not _belongs(domain, host) or cookie.is_expired():
            continue
        if provider == "xvideos" and cookie.name not in XV_TOKENS:
            continue
        # Some adapters produce unscoped copies; constrain them to the account site.
        domain = domain or "." + host
        rows.append([cookie.name, cookie.value, domain, cookie.path, cookie.expires,
                     cookie.domain_specified or not cookie.domain])
    if not rows:
        raise ValueError("No current session")
    # Preserve the selected browser inside the encrypted payload. Local video
    # lists are read afresh only when requested and the session still matches.
    if provider in {"youjizz", "xnxx"} and client.account.browser:
        return {"browser": client.account.browser, "cookies": rows}
    return rows


async def restore(client, provider, rows):
    host = HOSTS[provider]
    browser = None
    if provider in {"youjizz", "xnxx"} and isinstance(rows, dict):
        browser = rows.get("browser")
        rows = rows["cookies"]
    jar = CookieJar()
    tokens = {}
    for name, value, domain, path, expiry, domain_specified in rows:
        if not _belongs(domain, host) or not path.startswith("/"):
            raise ValueError("Invalid cookie scope")
        cookie = Cookie(0, name, value, None, False, domain, domain_specified, domain.startswith("."),
                        path, True, True, expiry, expiry is None, None, None, {})
        if not cookie.is_expired():
            jar.set_cookie(cookie)
            if provider == "xvideos" and name in XV_TOKENS:
                tokens[name] = value
    if provider in COOKIE_ACCOUNT_PROVIDERS:
        await connect_account_cookies(client, provider, jar, browser_name=browser)
        return ""
    cookies = client.core.session.cookies
    cookies.clear()
    for cookie in jar:
        cookies.jar.set_cookie(cookie)
    identity = await verify_account_session(client, provider)
    if provider == "pornhub":
        client.account.name = identity
        client.account.user = await client.get_user("https://www.pornhub.com/users/" + identity, load_html=False)
        client.logged = True
    elif provider == "xhamster":
        from xhamster_api.api import Account
        client.account = Account(client.core)
    elif provider == "xvideos":
        if tokens.keys() != XV_TOKENS:
            raise ValueError("Session tokens incomplete")
        client.get_account(cookies=tokens)
        # Its constructor adds unscoped duplicates. Keep verified and refreshed cookies.
        for cookie in list(cookies.jar):
            if not cookie.domain:
                cookies.jar.clear(cookie.domain, cookie.path, cookie.name)
    return identity
