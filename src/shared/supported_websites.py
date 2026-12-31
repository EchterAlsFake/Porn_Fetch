"""Offline website catalog for the native overview, keyed by the shared router."""
from .provider_routing import COLLECTION_SEGMENTS, PROFILE_SEGMENTS, PROVIDER_MODULES, provider_for_host
from .public_media import public_url_parts
from .translation_markers import QT_TRANSLATE_NOOP

# Describe only entry points exposed by Porn Fetch, not the whole provider API.
WEBSITES = {
    "beeg": (
        "Beeg", "beeg.com",
        QT_TRANSLATE_NOOP("SupportedWebsitesPage", "Videos and creator pages. Connect an account to browse personal lists and import followed creators."),
    ),
    "bellesa": (
        "Bellesa", "bellesa.co",
        QT_TRANSLATE_NOOP("SupportedWebsitesPage", "Use /videos/<id> for videos and /channels/<handle> or /performers/<handle> for profiles."),
    ),
    "empflix": (
        "EMPFlix", "empflix.com",
        QT_TRANSLATE_NOOP("SupportedWebsitesPage", "Videos and creator profiles. Connect an account for Watch Later, history, likes, favorites, playlists and subscription imports."),
    ),
    "eporner": (
        "EPorner", "eporner.com",
        QT_TRANSLATE_NOOP("SupportedWebsitesPage", "Videos, user uploads, performers and channels. Connect an account to browse personal lists and import subscriptions."),
    ),
    "porn": (
        "Porn.com", "porn.com",
        QT_TRANSLATE_NOOP("SupportedWebsitesPage", "Videos use /scene/<id>. Channels, performers and collections share /<slug>."),
    ),
    "porndoe": (
        "Porndoe", "porndoe.com",
        QT_TRANSLATE_NOOP("SupportedWebsitesPage", "Use /watch/<id> for videos and /pornstars-profile/<slug> or /channel-profile/<slug> for profiles."),
    ),
    "pornhat": (
        "Pornhat", "pornhat.com",
        QT_TRANSLATE_NOOP("SupportedWebsitesPage", "Use /video/<slug> for videos and /models/<slug> or /sites/<slug> for profiles. Also accepts pornhat.one."),
    ),
    "pornhub": (
        "PornHub", "pornhub.com",
        QT_TRANSLATE_NOOP("SupportedWebsitesPage", "Individual videos and Shorts, model, pornstar, user and channel pages, and public playlists."),
    ),
    "porntrex": (
        "PornTrex", "porntrex.com",
        QT_TRANSLATE_NOOP("SupportedWebsitesPage", "Videos, playlists, models, channels and member uploads. Connect an account to access favorites, albums and subscriptions."),
    ),
    "redgifs": (
        "RedGIFs", "redgifs.com",
        QT_TRANSLATE_NOOP("SupportedWebsitesPage", "Watch, embed and direct MP4 links. Users have profiles. Niches and public user collections are lists. Account likes, collections and followed creators include GIFs and still images."),
    ),
    "redtube": (
        "RedTube", "redtube.com",
        QT_TRANSLATE_NOOP("SupportedWebsitesPage", "Individual videos, pornstar, channel, amateur and user pages, and public playlists."),
    ),
    "spankbang": (
        "SpankBang", "spankbang.com",
        QT_TRANSLATE_NOOP("SupportedWebsitesPage", "Individual videos and pornstar, creator, profile or channel pages."),
    ),
    "thumbzilla": (
        "Thumbzilla", "thumbzilla.com",
        QT_TRANSLATE_NOOP("SupportedWebsitesPage", "Individual videos, pornstar, channel and amateur pages, and public playlists."),
    ),
    "tnaflix": (
        "TNAFlix", "tnaflix.com",
        QT_TRANSLATE_NOOP("SupportedWebsitesPage", "Use profile links for creators and channels, and collection links for featured categories. Connect an account for Watch Later, history, likes, favorites, playlists and subscription imports."),
    ),
    "tube8": (
        "Tube8", "tube8.com",
        QT_TRANSLATE_NOOP("SupportedWebsitesPage", "Videos and profiles on tube8.com, tube8.fr and tube8.es. Connect a tube8.com account for favorites, watch history and subscription imports."),
    ),
    "xfreehd": (
        "XFreeHD", "xfreehd.com",
        QT_TRANSLATE_NOOP("SupportedWebsitesPage", "Individual video links."),
    ),
    "xhamster": (
        "xHamster", "xhamster.com",
        QT_TRANSLATE_NOOP("SupportedWebsitesPage", "Individual videos and Moments, pornstar, creator, user and channel pages."),
    ),
    "xnxx": (
        "XNXX", "xnxx.com",
        QT_TRANSLATE_NOOP("SupportedWebsitesPage", "Individual videos and public user profiles. Connect your XNXX account to load liked videos and watch history from your browser."),
    ),
    "xvideos": (
        "XVideos", "xvideos.com",
        QT_TRANSLATE_NOOP("SupportedWebsitesPage", "Individual videos, pornstar/model and channel pages, and public playlists. Quickies are not supported."),
    ),
    "youjizz": (
        "YouJizz", "youjizz.com",
        QT_TRANSLATE_NOOP("SupportedWebsitesPage", "Videos, public user uploads and verified performer links. Connect your account for favorites and history from your YouJizz tab. Numbered popular, newest, top-rated, trending and HD lists are collections. General search is unsupported."),
    ),
    "youporn": (
        "YouPorn", "youporn.com",
        QT_TRANSLATE_NOOP("SupportedWebsitesPage", "Individual videos, pornstar pages, channels and public video collections."),
    ),
}

WEBSITE_NOTICES = {
    "porn": QT_TRANSLATE_NOOP(
        "SupportedWebsitesPage",
        "Only videos that play directly on Porn.com are supported. I couldn’t confirm that downloads still work.",
    ),
}


def supported_websites(query: str = "") -> list[dict]:
    """Filter names locally and resolve pasted addresses using public host rules."""
    query = query.strip()
    provider = None
    if any(char in query for char in "./:?#@"):
        url = "https:" + query if query.startswith("//") else query
        if "://" not in url:
            url = "https://" + url
        try:
            host = public_url_parts(url).hostname
        except ValueError:
            return []
        provider = provider_for_host(host or "")
        # Allow partial names and domains while typing, but never treat part of
        # a pasted URL as a substring search.
        if provider is None and any(char in query for char in "/:?#@"):
            return []

    term = query.casefold()
    sites = []
    for key in PROVIDER_MODULES:
        name, domain, details = WEBSITES[key]
        if provider is not None:
            if key != provider:
                continue
        elif term not in name.casefold() and term not in domain:
            continue
        sites.append({"id": key, "name": name, "domain": domain, "details": details,
                      "notice": WEBSITE_NOTICES.get(key, ""),
                      "profiles": key in PROFILE_SEGMENTS, "collections": key in COLLECTION_SEGMENTS})
    return sorted(sites, key=lambda site: site["name"].casefold())
