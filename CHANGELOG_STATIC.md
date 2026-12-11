# v4.0.2

- Pornhub, XVideos, and xHamster sign-in remains available for account browsing
  and collections. Porn Fetch uses separate guest sessions for downloads,
  including retries and resumed jobs across all supported providers.
- Porn Fetch blocks items it identifies as paid or private. Items with unknown
  access stay visible and can be tried as a guest. If the website refuses
  access, Porn Fetch explains why the download may be unavailable.
- Resumed jobs check guest access again. Older partial downloads may restart
  when their saved download state cannot be verified as coming from a guest session.
- RedGIFs now has separate views for liked GIFs and liked images. You can also
  open a saved collection and choose which to load. GIFs download as MP4s and
  still images save as JPEGs.
- YouPorn accounts can open favorites, collections and watch history. RedTube
  accounts can open likes, favorites, playlists and watch history.
- Import the creators you follow on RedGIFs, YouPorn or RedTube from the
  Creators page. Import again later to pick up new follows without duplicating
  creators you already added.
- Choose **Remember session on this device** to save an encrypted sign-in.
  Saved accounts start locked. Unlock one with your passphrase or a supported
  device method when you want to use it.
- Press **Ctrl+K** on desktop to find an action by name. A two-finger swipe on
  the touchpad goes back or forward, and scrolling now responds directly to
  the mouse wheel or touchpad.
- Settings are grouped by task, and the custom filename field keeps long
  patterns readable as you edit. When loading a list, you can narrow it by
  title, creator, tags, duration, resolution or date.
- The interface is now available in French, Dutch, Brazilian Portuguese and
  Bengali. The existing translations also cover the new account controls.
- Fixed a crash on Linux Wayland that could occur when maximizing the window
  or switching to fullscreen during startup.
- Updated the Pornhub SDK to 6.0.3 for safer playback retries and fixed channel
  pagination on supported language sites and sort modes.
- Includes the removal of preset age cookies from Pornhub, RedTube, and Tube8
  introduced in v4.0.1.
