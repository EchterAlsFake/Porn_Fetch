# Supported websites in Porn Fetch 4.1.0

Porn Fetch accepts individual video links from **21 websites**. You can connect
accounts on **14** of them and import subscriptions from **10**.

On desktop, paste a full link into **Queue**. On mobile, open **Add videos**.
In the [CLI](CLI.md), use `--url` for one video, `--model` for a profile or
channel, or `--playlist` for a collection. General keyword searches and
unlisted sites such as MissAV and HQporner are unsupported.

## What you can load

Every row accepts individual video links. A dash means that the additional feature
is unavailable. The last column shows whether you can copy followed creators
into [Creators](CREATORS.md) on desktop and Android.

| Website | Other public links | Lists available after sign-in | Import follows |
| --- | --- | --- | --- |
| Beeg | Creator pages | Following feed, followed creators, saved videos and collections, likes, Watch Later | Yes |
| Bellesa | Channels, performers | — | — |
| EMPFlix | Profiles, performers, channels | Watch Later, history, likes, favorites, playlists, subscriptions | Yes |
| EPorner | User uploads, performers, channels | Subscriptions, Watch Later, favorites, history, playlists | Yes |
| Porn.com (native videos only, downloads unverified) | Channels, performers, collections | — | — |
| Porndoe | Performers, channels | — | — |
| Pornhat | Models, sites | — | — |
| PornHub | Shorts, models, performers, users, channels, playlists | History, recommendations, subscription feed, favorites | Yes |
| PornTrex | Models, channels, member uploads, playlists, album images | Playlists, favorite videos and albums, subscribed members and their videos and albums | Yes |
| RedGIFs | Users, niches, public user collections, embed and CDN MP4 links | Liked GIFs, liked images, collections, following | Yes |
| RedTube | Performers, channels, amateurs, users, playlists | History, likes, favorites, playlists, subscriptions | Yes |
| SpankBang | Performers, creators, profiles, channels | — | — |
| Thumbzilla | Performers, channels, amateurs, playlists | — | — |
| TNAFlix | Profiles, performers, channels, featured categories | Watch Later, history, likes, favorites, playlists, subscriptions | Yes |
| Tube8 | Performers, channels, amateurs, users | Favorites, history, subscriptions on tube8.com | Yes |
| XFreeHD | Photo albums in the CLI | — | — |
| xHamster | Moments, performers, creators, users, channels | Likes, account playlist by link | — |
| XNXX | Public user profiles and performers | Likes, history | — |
| XVideos | Performers, models, profiles, channels, playlists | Watch Later, history, likes | — |
| YouJizz | Public user uploads, verified performers, numbered lists | Favorites, history | — |
| YouPorn | Performers, channels, collections | Collections, favorites, subscriptions, history | Yes |

## Accounts, quality and limits

- Open **Account** to connect a site. See [saved sign-ins](ACCOUNT_SESSIONS.md)
  for unlocking, temporary sessions and removing a local sign-in.
- XNXX keeps likes and recent views in the browser. YouJizz uses the history
  from an open tab. If automatic import is unavailable, the account page
  explains which links, IDs or history data to supply.
- You can import subscriptions again to pick up new follows. Existing creators
  are skipped. TNAFlix imports can include categories.
- Porn Fetch checks public access separately from your account lists. Paid and
  private items are blocked when identified. Availability can vary by region.
- The free plan supports up to 720p and previews the first five videos on public
  profiles, channels and playlists. Account lists are exempt from the five-item
  preview. See [licensing](LICENSING.md) for the full limits.
- EPorner downloads at 1080p and above require an EPorner sign-in and Porn Fetch
  Premium. Some YouPorn MP4s require Premium when resolution is unknown.
- RedGIFs GIFs save as MP4s and still images as JPEGs. PornTrex offers original
  images only. Images over 720 pixels on the shorter side require Premium.
  The CLI also supports PornHub and XFreeHD photo albums.

## Link details

| Site | Accepted forms and exceptions |
| --- | --- |
| Bellesa | Use `/videos/<id>`, `/channels/<handle>` or `/performers/<handle>` on bellesa.co. A quality listed as 480 on the site may be measured as 450p. |
| EPorner | Use `/profile/<name>` or its uploaded videos tab. |
| Porn.com | Only videos that play directly on Porn.com are supported. **I couldn’t confirm that downloads still work.** Video links use `/scene/<id>` with an optional title. If a link redirects to another supported site, paste that site’s direct video link instead. Channels, performers and collections use `/<slug>` and may be empty when all videos are referrals. |
| Porndoe | Use `/watch/<id>`, `/pornstars-profile/<slug>` or `/channel-profile/<slug>`. |
| Pornhat | Use `/video/<slug>`, `/models/<slug>` or `/sites/<slug>` on pornhat.com or pornhat.one. Localized .com domains include de, fr, es, it, pt and hi. |
| PornTrex | Use `/members/<id>/videos` for uploads and `/playlists/<id>/<slug>` for playlists. Keep the `#image-<id>` fragment when linking an album image. |
| RedGIFs | Use the profile option for a user and the playlist option for a niche or collection. |
| Tube8 | Public links work on tube8.com, tube8.fr and tube8.es. Sign in on tube8.com. |
| XVideos | Quickies are unsupported. |
| YouJizz | Use `/videos/<slug>-<id>.html`, `/videos/embed/<id>` or `/profile/user/<id>`. Numbered popular, newest, top-rated, trending and HD lists count as collections. Only verified performer directory entries qualify as profiles. |

The table describes supported link types. SpankBang requires manual checking.
Beeg creator pages and PornTrex and Thumbzilla playlists still lack verified
public examples in the [automated collection tests](../src/tests/collection_cases.py).
