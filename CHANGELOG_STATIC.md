# v4.1.0

You can now sign in on 11 more websites.

### Before You Update

- You can use your account to browse favorites, playlists and other lists. Porn Fetch checks public access as a guest, even when you retry or resume a download. It blocks videos the website marks as paid or private.
- [EPorner] For public videos at 1080p and above, you'll need both an EPorner sign-in and Porn Fetch Premium. You can still download up to 720p without signing in.
- Some unfinished downloads from older versions may start over. If Porn Fetch can't verify the saved progress, it keeps the old partial files with `.unverified-` in their names.
- Removed the Lite and Strict SNI obfuscation modes. If you had one enabled, Porn Fetch will ask how you want to connect before it makes any requests. You can keep your usual connection, use Tor, set up an HTTPS proxy or require ECH for media.
- [Jellyfin] If your server is on another computer, use an HTTPS address for library notifications. This includes servers on your home network. HTTP still works on localhost.
- If you enabled error reporting before the latest disclosure, you'll need to opt in again. Detailed reports stay off unless you selected them.
- [CLI] The CLI reads preferences from `settings.json` and leaves old `config.ini` files alone. If you only have an INI file, check your settings before downloading.
- If you've never saved an update channel, Porn Fetch follows the channel of the build you installed. A saved Stable or Beta choice takes priority.

### Accounts and Creators

- The app and CLI now support accounts on 14 websites. On desktop you can reuse your browser sign-in.
- [Beeg] Added your following feed, saved videos and collections, likes and Watch Later.
- [EMPFlix, TNAFlix] Added Watch Later, history, likes, favorites, playlists and subscriptions.
- [EPorner] Added favorites, Watch Later, history, playlists and subscriptions.
- [PornTrex] Added playlists, favorite videos and albums, subscribed members and their videos and albums.
- [RedGIFs] Added separate lists for liked GIFs and liked images. You can also pick a saved collection or a creator you follow. GIFs save as MP4s and pictures as JPEGs.
- [RedTube, Tube8, YouPorn] Added favorites, watch history and subscriptions. RedTube also has likes and playlists, and YouPorn has collections. For Tube8, use your tube8.com account.
- [XNXX, YouJizz] Added likes on XNXX, favorites on YouJizz and watch history on both. Some of these lists need data from the browser you used to watch the videos.
- [Desktop, Android] You can import the creators you follow on PornHub, Beeg, EMPFlix, EPorner, PornTrex, RedGIFs, RedTube, TNAFlix, Tube8 and YouPorn. Run the import again when you follow someone new. Creators you've already added are skipped.
- [Desktop, Mobile] Use **Save sign-in** to remember an account on this device. Porn Fetch encrypts the session and locks it when you restart. You can also sign in temporarily without replacing the saved account.
- Unlock a saved account with a passphrase, a supported PIN or security key on desktop, or your device's unlock method on mobile. Phones and tablets lock saved accounts again when the system suspends the app.

### Website Support and Fixes

- [Beeg] Added creator pages.
- [EPorner] Added user profiles and their uploaded videos.
- [PornTrex] Added member uploads, playlists and individual pictures from albums.
- [EMPFlix] Added channel pages.
- [TNAFlix] Added featured categories. You can also import categories you follow.
- [PornHub] Fixed loading later pages of channel videos on localized sites and with different sort orders. Updated the PornHub API to handle playback retries.
- [PornHub, RedTube, Tube8] If part of a video is missing from the stream, Porn Fetch now tries to download the same video as an MP4. This also works for PornHub Shorts.
- If a list doesn't say whether a video is public, Porn Fetch tries the link as a guest and explains when the website won't allow a download.

### Downloads

- [Desktop] Paste a video, channel or playlist link into the same box. If loading fails, you can edit the link or retry without pasting it again.
- You can filter a list by title, creator or tags without writing a regular expression. Pick a date from the calendar, set a duration or resolution range, or load just part of a list. Regular expressions are still available.
- [Desktop] **Clear list** removes videos marked **Ready**, **Stopped** or **Failed**. It leaves active transfers, files and download history alone. Removed the wrong video? You have 15 seconds to undo it.
- [Desktop] Videos you hadn't started before closing Porn Fetch now come back as **Ready**. Restoring the queue doesn't start any downloads.
- [Desktop] The status bar shows your combined download speed, connection and sign-in progress. You can now see when Porn Fetch is waiting for a connection or joining downloaded parts into one file.
- [Desktop] Use **Show in folder** after a download finishes or an existing file is skipped.
- [EMPFlix, PornDoe, TNAFlix, XFreeHD] Fixed paused downloads starting over when a website changes the download link. You can resume where you left off if Porn Fetch is still open and can verify the file.
- Fixed downloads getting stuck for hours when a website limits requests. If the wait is longer than you've allowed in Settings, Porn Fetch stops the download and tells you when you can try again.
- If you've enabled retries, Porn Fetch now tries again when a website sends an empty video segment. If the first request stalls, the retry can start after about a second.
- Fixed Porn Fetch dropping the leading dot from hidden folder names when you use a full path in your filename pattern.
- Fixed a license check permanently changing your preferred quality to 720p. Activating Premium keeps your choice and selects **Best available** only if you haven't picked a quality.

### Interface

- [Desktop] Press **Ctrl+K** to find an action or setting by name and **F1** to see the shortcuts. **Ctrl+L** focuses the link box and **Ctrl+Enter** starts the selected downloads.
- [Desktop] Swipe with two fingers on the touchpad to go back or forward. Fixed the delay when scrolling with the mouse wheel or touchpad.
- [Desktop] **Queue** is where you add videos. **Transfers** shows this session's downloads. **Insights** shows your statistics and explains how to turn on download history.
- [Desktop] Grouped settings by task and made long filename patterns easier to edit.
- [Desktop] Fixed tab names getting cut off and buttons in Settings becoming hard to reach when you use larger text.
- [Desktop] Fixed a problem where the file and folder dialogs could select the wrong location when a folder name contained `#`, `?` or `%20`. Porn Fetch now warns you and asks you to choose again.
- Expanded screen privacy to cover more names, folder paths and links. Links are still visible while you're editing them.
- Open **Settings → Free up space** to see how much temporary download data you can remove. You can review the estimate before deleting anything. Some unfinished downloads may need to start over.
- [Desktop] If I ask you for a log file, go to **Settings → System & data → Diagnostics → Open log folder** or search for it with **Ctrl+K**. Opening the folder doesn't send me anything. Check the files for private details before sharing them.

### Privacy and Network

- Added **Require a protected connection**. You can tell Porn Fetch to use a specific network interface, proxy or Tor for all traffic. If that connection drops, downloads can wait and retry. You can stop them while they wait.
- Added **Check connection** so you can test your settings without starting a download. **Start a signed-out session** clears active website sessions and locks accounts you've saved.
- Missing settings now use the same defaults on every installation. This includes Applied Privacy for encrypted DNS, no backup server and best-effort ECH for direct media connections. Your saved choices stay in place.
- Update and license checks can use your backup DNS server if the primary lookup fails.
- You can import a certificate for an HTTPS proxy. If you previously turned off certificate checks, Porn Fetch turns them back on and asks you to review the risks before making an exception for a proxy.
- Switching between a direct connection, a proxy and Tor for all traffic signs you out of websites. You can unlock your saved accounts again on the new connection.
- Fixed a bug that could send a cookie to the wrong website when two websites used the same cookie name.
- Added **Automatic**, **Prefer** and **Strict** for post-quantum key exchange. **Prefer** is the default. **Strict** can stop a download if even one of the servers it needs doesn't support it.
- [CLI] Use `--pq-mode auto`, `--pq-mode prefer` or `--pq-mode strict` for one run without changing your saved settings.
- If the license server is unreachable, you can choose **Verify once**. This sends your license key and installation ID over a direct HTTPS connection using system DNS. It bypasses the app's proxy, Tor and other connection settings for this check only.
- Optional error reports now go to my own GlitchTip server. Both reporting levels also send the time it took to look up video details for a random 1% of successful lookups. These timings leave out the video, website and account.
- Local logs now hide more personal details, including usernames, proxy passwords and the part of a video link after the website name.
- Fixed the app printing video and creator links in the terminal when you added them to the queue.

### Platform Fixes

- [Linux] Fixed a Wayland crash when maximizing the window or switching to fullscreen during startup.
- [Linux] When running from source, use `python main.py --fresh` to try Porn Fetch with separate settings, history and downloads.
- [Windows] Fixed problems with certificate paths containing non-English characters and with verifying the signed changelog.
- [macOS, Linux] If **Show in folder** can't select the file, Porn Fetch opens the folder it was saved in.
- [Desktop] Update checks now stay on the selected connection when retrying. Fixed updates retrying after a certificate error.
- [Android] Porn Fetch now detects switches between Wi-Fi and mobile data. If a transfer restarts after the switch, it may use mobile data.
- [iOS] Added built-in Tor for updates and license checks or all app traffic. Fixed a crash on startup and improved handling of network changes.

### Translations

- Added translations for French, Dutch, Brazilian Portuguese and Bengali. Updated German for the new settings and account pages.
- Updated Spanish, Hindi and Simplified Chinese. All nine interface languages are available after installing the desktop update.
