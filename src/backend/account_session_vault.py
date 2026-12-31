"""Save and reconstruct only a connected provider's HTTP session in a fresh client."""
from http.cookiejar import Cookie, CookieJar

from src.shared.account_capabilities import ACCOUNT_PROVIDERS, COOKIE_ACCOUNT_PROVIDERS
from src.shared.provider_accounts import (
    XVIDEOS_TOKENS,
    bind_xvideos_account,
    connect_account_cookies,
    verify_account_session,
)


def snapshot(client, provider):
    definition = ACCOUNT_PROVIDERS[provider]
    rows = []
    jar = client.account.copy_session_cookies() if provider in COOKIE_ACCOUNT_PROVIDERS else client.core.session.cookies.jar
    for cookie in jar:
        domain = cookie.domain
        if cookie.is_expired() or (domain and not definition.accepts_cookie_domain(domain)):
            continue
        if provider == "xvideos" and cookie.name not in XVIDEOS_TOKENS:
            continue
        # Some adapters produce unscoped copies; constrain them to the account site.
        domain = domain or "." + definition.cookie_host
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
    definition = ACCOUNT_PROVIDERS[provider]
    browser = None
    if provider in {"youjizz", "xnxx"} and isinstance(rows, dict):
        browser = rows.get("browser")
        rows = rows["cookies"]
    jar = CookieJar()
    tokens = {}
    for name, value, domain, path, expiry, domain_specified in rows:
        if not definition.accepts_cookie_domain(domain) or not path.startswith("/"):
            raise ValueError("Invalid cookie scope")
        cookie = Cookie(0, name, value, None, False, domain, domain_specified, domain.startswith("."),
                        path, True, True, expiry, expiry is None, None, None, {})
        if not cookie.is_expired():
            jar.set_cookie(cookie)
            if provider == "xvideos" and name in XVIDEOS_TOKENS:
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
        if tokens.keys() != set(XVIDEOS_TOKENS):
            raise ValueError("Session tokens incomplete")
        bind_xvideos_account(client, tokens)
    return identity
