# v4.2.0

I went through Porn Fetch one file at a time for 4.2. That turned into quite a list. :)

You can switch apps on Android while your downloads keep going, browse a playlist without waiting for every video to load and download two videos with the same title without one getting in the other's way.

### Android and iOS

- [iOS] Fixed downloads showing **Failed** at 99% even though the whole video was already on your phone. If you haven't chosen an export folder, Porn Fetch keeps the video in the app and marks it as finished. It also recognizes that copy next time.
- [iOS] Fixed a problem that stopped Porn Fetch from joining the parts of a streamed video into a playable MP4 when you downloaded it from the queue.
- [iOS] Reduced the default number of video parts downloaded at the same time from 20 to 3. Your own setting stays in place if you've changed it.
- [Android] Fixed a startup crash that could stop the app from opening before you even got to setup.
- [Android] Fixed downloads pausing as soon as Porn Fetch went into the background. The ongoing notification leaves out the title and link and goes away when the last download finishes or you cancel it.
- [Android] Fixed some video players refusing to open downloads because the file had the wrong extension. Streams saved as MPEG-TS now end in `.ts`. MP4s keep their `.mp4` extension.
- [Android] Fixed **Free up space** leaving a second copy of a video inside the app after you'd exported it. Porn Fetch checks the exported copy before deleting the one in the app. If you moved, changed or deleted the export, it keeps the original.
- [Android] If you stop an export after the video has finished downloading, Porn Fetch keeps the finished copy so you can try again.
- [Android] Fixed problems saving to folders chosen with the system file picker. An interrupted copy no longer risks deleting an existing file with the same name.
- [Mobile] **Download selected** now shows how many videos you've picked. Fixed active downloads getting included in the selection.
- [Mobile] If a link fails to load, you can edit it and try again. Finishing an earlier lookup won't erase a new link you've typed or take you back to a page you've left.

### Website Support and Fixes

- Updated support for all 21 websites. To find a site under **Supported websites**, type part of its name, enter its domain or paste a link.
- [TNAFlix] Fixed the site missing from the **Playlists and collections** filter even though you could load featured categories.
- [Porn.com] I've kept it on the list for now. Only videos that play directly on Porn.com are supported, and I couldn't confirm that downloads still work. Some pages only link to other sites and may appear empty. If you end up on another supported site, paste the video link from there.
- [PornHub, xHamster] Fixed PornHub Shorts and xHamster Moments getting mixed up with full videos in your history and download folder. Downloading one could make Porn Fetch skip the other.
- [PornHub] If PornHub blocks playback or asks you to wait, you can now see why the download stopped and when you can try again.
- [XNXX] Fixed loading creator links that use `/porn-maker/`.
- [EPorner] Fixed links to the same video in different languages showing up as separate videos.
- [PornTrex] Fixed pictures from the same album getting mistaken for one another.
- [RedGIFs] Fixed missing or incorrect quality options. Porn Fetch can check the resolution without downloading the whole clip and can still find the HD version if the SD link is broken.
- [RedGIFs] Fixed the quality changing when a download link expired. Creator video scans also skip still pictures.
- [PornHub, EPorner, RedGIFs, SpankBang, XVideos, YouJizz, YouPorn] Fixed duplicates when you added a video through the embedded player and later used the regular video link.
- [EMPFlix, TNAFlix] Fixed different links to the same video getting separate entries in creator lists and download history.
- Fixed links to lookalike domains being mistaken for supported websites. A profile link that sends you to a different website is no longer treated as the original profile.
- Fixed missing creator names when a site only lists the uploader. A missing name or an invalid upload date no longer gets in the way of downloading a video.

### Adding Videos and Picking a Quality

- Large playlists and creator pages now show up sooner. If a video says **Listed**, you can start the download right away or load the quality options first to pick a resolution.
- You can click **Download** while the qualities are loading. Porn Fetch uses the lookup that's already running. Selecting a whole list no longer opens every video on the website at once.
- When you paste a single link, the title can appear before the quality options. If you cancel or the link fails, the empty row disappears.
- Removing a video or clearing the list stops the lookups for those rows. Cancelling one list no longer interrupts another one.
- One broken video no longer spoils the rest of a page. If you ask for videos 10 to 20 and number 12 is missing, Porn Fetch skips it and still stops at 20.
- If the next page fails to load, you keep the videos found so far and get a message about the missing page.
- You can add individual videos again even if you've set the list limit to zero.
- Fixed filters skipping videos because the preview showed the wrong length. Porn Fetch checks the full details when it needs them and skips that extra work if you're just choosing videos by number.
- [Bellesa, XNXX] Fixed some creator pages mixing up minutes and seconds when showing how long a video is.
- Fixed videos with an unknown resolution slipping through a maximum resolution filter.
- Fixed older saved filters losing their resolution or applying to the wrong lists. If one search pattern is invalid, you can edit it without losing your other filters.
- The filter editor points out which field needs fixing and waits until the whole set is valid before applying your changes.
- If you pick a quality yourself, Porn Fetch remembers it after a restart, even if it happened to be your default at the time.
- Fixed queued and resumed downloads using outdated quality options after a change to your account or Premium access. Your preferred quality stays saved for when it's available again.

### Downloads and the Queue

- Fixed two downloads with the same title trying to save to the same file. If you download the list again in a different order, Porn Fetch can still tell which file belongs to which video.
- If you already have a file called `Video (2).mp4`, Porn Fetch checks whether it belongs to that download before reusing it. It also leaves files you've edited alone.
- Fixed resuming a download in the wrong folder after changing your filename pattern or folder layout. Porn Fetch looks for the work you've already done first.
- Fixed saving and resuming videos with very long filenames, especially names with non-English characters.
- Fixed empty files, folders and the remains of a failed download being mistaken for finished videos.
- Fixed the progress bar counting video parts that failed to save or counting them twice on retry.
- Fixed progress going backwards while Porn Fetch joins video parts together. You'll see 100% once the finished file is in place.
- If Porn Fetch tries an MP4 after a stream fails and the MP4 is incomplete too, it keeps the parts you already downloaded for another try.
- Fixed **Stop** hanging while FFmpeg was working on a video. A failed or cancelled conversion leaves an existing video in place.
- Fixed a last-second click on **Stop** leaving a failed download stuck on **Stopping** with no way to retry.
- Fixed closing Porn Fetch just as a download finished sometimes deleting the finished file.
- Fixed cleanup following links to folders outside the download. You can still cancel a download if a temporary file is missing or can't be deleted.
- Fixed **Undo** and **Retry** losing track of which filename a download was using. The count of videos you can clear now updates as you add and remove them.
- **Transfers** shows which downloads you've removed from the queue. If the list is empty, you can use **Go to queue** to add videos.
- [Desktop] **Show in folder** now opens the right file for each entry in **Transfers**, even after you remove it from the queue and start another download.
- [Desktop] Fixed queue changes getting lost when you edited the list during a save. If saving fails, Porn Fetch tries again, including when you quit.
- [Desktop] Fixed duplicate downloads appearing after a restart. If one queue entry is damaged, Porn Fetch can still bring back the others.
- [Desktop] Porn Fetch backs up a damaged queue before repairing it. If the file can't be read or came from a newer version, the app leaves it alone.
- [Desktop] Fixed videos you hadn't opened yet losing their filename pattern or quality choice when you restarted Porn Fetch.

### Accounts and Saved Sign-ins

- [Desktop] Fixed browser imports picking up expired sign-ins or cookies from the wrong site. Automatic import stops as soon as it finds a working sign-in. If you pick a browser, Porn Fetch only checks that one.
- [XVideos] Fixed sign-in failures caused by combining parts of two incomplete browser sessions.
- [XNXX, YouJizz] Fixed reading likes or history from a different browser than the one you signed in with.
- [Beeg] Fixed a problem finding your existing Beeg sign-in when importing it from a browser.
- If you try to sign in again and it fails, you keep your working session. Checking an account's status no longer starts a new session.
- Fixed temporary connection problems and unavailable lists being mistaken for an expired sign-in. You can retry the connection check for a saved account.
- Fixed empty playlists getting stuck on **Loading**.
- Fixed long account lists ending early and Porn Fetch asking the site for an extra page after reaching your limit.
- Fixed being asked for information that only applies to a different sign-in method. Leaving the form clears pasted account details and lists.
- Fixed the keyboard losing its place after resizing the sign-in form or correcting an error.
- When you save a sign-in, Porn Fetch tells you if your two PINs or passphrases don't match. Fixed emoji counting twice toward the passphrase length.
- Fixed interrupted attempts to save or remove an account leaving behind an unlock key. If removing a key fails, you can try again.
- [Windows] Improved the messages for a locked saved account, a wrong PIN and an unlock key that's been removed.
- [Android, iOS] You can forget a saved account even if fingerprint or face unlock is no longer available.
- [iOS] Fixed outdated Touch ID and Face ID options when returning to the app. Cancelling an unlock or changing your device security settings now gives you the right message on the account you're unlocking.

### Creators

- Fixed slightly different links adding the same creator twice. Links to later pages of a list now lead back to the same subscription. Your sorting and filter choices stay in the link.
- Importing your follows again skips creators you've already added without opening each of their profiles. Fixed missing creators on later pages of long lists.
- If two creators share a video, Porn Fetch keeps it on both lists and downloads it once. Ignoring it for one creator won't prevent the other from downloading it.
- Fixed repeat scans resetting download progress. A failed scan also keeps the last successful scan as the starting point for the next one.
- Fixed scans looking like they were still running after an error at the end. A temporary problem saving progress no longer makes Porn Fetch repeat the whole scan.
- You can see videos as the scan finds them. The page now tells you when a scan finished without finding any videos.
- Fixed downloads starting just after you paused them. A late click on **Download** or **Pause** can no longer take over another creator's transfer or hide a failure.
- Fixed the wrong videos or removal prompt appearing if you switched creators quickly. Changing the filter takes you back to the first page.
- Fixed a successful save showing up as failed if the list couldn't refresh. Finishing a save won't close a different creator you're already editing.
- Reduced the work Porn Fetch does while you browse creators or watch several downloads at once. Opening a page no longer makes it check the download queue again.

### Moving and Backing Up Your Library

On desktop, open **Creators** and choose **Move location** for a subscription. Choose **Move files** to have Porn Fetch move the videos or **Locate moved files** if you've already moved them yourself.

- Before you confirm, you can see how many videos are missing and whether your default download folder will change. Porn Fetch saves a backup of the database before making changes.
- Fixed old previews staying active after you cancelled, picked another folder or changed a file. Porn Fetch asks you to review the move again if anything changed.
- Fixed moves into overlapping folders or through links that could send files somewhere unexpected. Existing files in the new folder are left alone.
- Porn Fetch compares each copy with the original. If it has a record of how the file looked when you downloaded it, it checks that too. If saving the new location can't be confirmed, you keep both copies.
- If you change a file while it's being moved, cleanup leaves the original alone. Cancelling a move also leaves unrelated files in the new folder intact.
- Fixed the default download folder still pointing to the old location when it was inside the folder you moved.
- **Quick check** and **Full verification** skip files that change while they're being checked. You can use the library again as soon as you cancel a check.
- Fixed a problem where Porn Fetch could no longer tell if you'd changed a file after a failed retry or a skipped download.
- Moving, locating and checking videos now leave photo album folders downloaded with the CLI alone.
- **Export library** won't overwrite an existing backup. Choose a new filename. Keep the archive private. It contains your history and a database backup. Your videos stay in their folders.
- Fixed incomplete or damaged archives getting through the import checks. Porn Fetch also checks for changes since you opened the import preview, even if the number of records is the same.
- **Merge** keeps local preferences and unfinished downloads. **Replace** asks you to confirm which history, subscriptions and saved progress you'll lose. Both leave your video files alone.
- Imported subscriptions start with automatic scans and downloads off. Downloads that were running on the other device come in paused. The next **Quick check** verifies the files on this device.

### History and Statistics

- Your success rate now counts only completed and failed downloads. Paused, cancelled and pending items no longer bring it down. If you haven't finished any downloads yet, you won't see a misleading 0%.
- The app and CLI use the latest recorded result for each video. Retrying one video ten times won't count as ten different downloads.
- Fixed two lists with the same name sharing one total. Also fixed incorrect file sizes and dates affecting the totals and last activity.
- Fixed the list of sources getting stuck on an empty page when your history got shorter. You can move between pages with the keyboard.
- **Insights** explains when history is off, empty or temporarily unavailable. If a refresh fails, you can retry and see which totals are from the last successful check.
- Fixed an older refresh replacing newer results. Porn Fetch also spends less time counting downloads when you're on another page.
- Fixed the CLI missing downloads you started from an account in the app. Both now recognize the public video link without saving extra account details in it.
- Fixed interrupted imports of old history creating duplicates or skipping the remaining entries. One unusable link no longer blocks the rest.
- Fixed the history service starting twice, getting stuck on startup or staying disconnected after it closed unexpectedly. Porn Fetch finishes saving pending changes when you quit.
- If you change the database folder several times, Porn Fetch now moves it to the last folder you picked. Change it back before you quit to cancel the move. If saving settings or closing the database fails, the data stays put.

### Jellyfin and Media Library Export

- Fixed videos with the same name getting each other's artwork or details. Porn Fetch also leaves unrelated posters and information files alone.
- If the website changes the poster format, you keep the old cover until the new one has been saved.
- Fixed upload dates shifting by a day, rounded video lengths being saved as exact times and links losing the part that identifies the video.
- Turning on automatic export now leaves downloads already in progress alone.
- Fixed a folder permission problem showing up as a Premium error.
- If the files saved but Jellyfin didn't get the message, you can retry just the notification. Porn Fetch checks that the original file is still there first.
- [Windows] Fixed a Jellyfin folder mapping pointing to the wrong drive.

### Premium

- If you're offline when you deactivate Premium, Porn Fetch remembers to free up the device slot when it can reach the server again, even after a restart.
- Fixed showing a device as removed before the server confirmed it. If the connection drops halfway through, Porn Fetch checks what happened before trying again.
- Fixed the app and CLI getting in each other's way when you replaced or deactivated a license. An older session can't deactivate a different installation.
- **Verify once** now only checks your license. Fixed a bug where it could also retry a previous deactivation.
- Fixed a failed manual check making you wait until the next daily check. Also fixed the Premium status getting stuck or showing the same warning several times.
- If you pick a license file or paste a key that's too large, Porn Fetch leaves your current license alone.
- [Android] Fixed the app freezing while reading a license from the system file picker.

### Privacy and Network

- Fixed a bug where **Start a signed-out session** could leave you signed in the next time you opened a video.
- Fixed Porn Fetch showing your old connection as active after a change failed. The status bar now tells you when video traffic is blocked, even if Tor itself is connected.
- If a server goes down while you're using Tor, Porn Fetch no longer blames Tor for the outage. Old warnings disappear when the problem clears or you change connections.
- If an update asks how you'd like to connect, Porn Fetch waits for you to confirm your choice before going online. Moving through the options with a remote no longer picks one for you.
- Fixed Porn Fetch asking for more parts of a video after the website told it to wait. If two waiting periods overlap, Porn Fetch respects the longer one.
- Porn Fetch stops retrying if a site blocks access or asks for a CAPTCHA. It also won't automatically submit your password again if the site asks you to slow down.
- Fixed proxy addresses with IPv6 or special characters in the username or password. Changing the proxy clears results and certificate exceptions for the old one.
- After you pause typing, Porn Fetch tests the proxy with a small download from Cloudflare. Fixed sign-in pages, redirects and incomplete downloads counting as successful tests.
- Fixed the proxy speed estimate including time spent waiting for the server to respond. You can now see that wait separately. The IP shown is the proxy server you connected to, which may differ from the address websites see.
- Fixed misleading certificate warnings when the proxy was using the wrong port or protocol. Porn Fetch also explains when your Tor or encryption settings prevent the test.
- Fixed anonymous mode leaving folder names, account details, errors and parts of your history visible on several screens and in open dialogs.
- Fixed error messages and copied reports revealing parts of links and folder names that contained spaces. Turning off debug logging now closes the log file straight away.
- Fixed certain invalid settings being read as permission to send error reports.

### Setup and Settings

- Fixed setup moving on when it couldn't save your choices. You can retry the same step. If saving the very last step was interrupted, you don't have to go through the whole setup again.
- Cancelling the folder picker or choosing a folder you can't use now leaves your previous choice in place.
- Fixed update checks and background tasks starting twice or starting before setup was finished.
- If Porn Fetch can't save a change, it tells you and shows the previous setting again. Resetting your settings won't overwrite a file the app can't read.
- The reset confirmation now explains that you'll lose your proxy, Tor and DNS settings. Your downloads and error reporting choice stay as they are.
- Fixed performance settings showing different limits on desktop and mobile. You can enter decimals with a comma if that's what your region uses.
- If you leave a number half typed and move to another field, Porn Fetch restores the last valid value.
- Fixed the filename editor highlighting the wrong part of a pattern when two fields were next to each other or you pasted several lines. The colors are easier to read at low brightness.
- Fixed quality choices in Settings and keyboard shortcuts in the queue letting you select qualities you couldn't download.
- Porn Fetch now sets up each website the first time you use it. Changing the cache size or an accessibility setting no longer reconnects you to every site.
- [iOS] Fixed the default download folder pointing to an old location after an app update.

### Interface and Notifications

- [Windows, macOS, Linux] Made the app icon fill more of the available space. It should be easier to spot in the taskbar, Dock and application menu, especially at small sizes.
- [Desktop] Fixed the splash screen appearing off-screen on some multi-monitor setups or staying over the main window. Also fixed sizing on small screens and Linux with Wayland.
- [Desktop] Fixed a crash when closing the window. Closing Porn Fetch during startup also stops background tasks from starting after the window disappears.
- Fixed long video details, translated buttons and confirmation messages getting cut off on smaller screens. More dialogs can scroll, and pressing Escape returns you to the control you were using.
- [Android] Fixed hard-to-read navigation labels, the **Supported websites** title getting cut off on tablets and the typing hint covering the field when using a remote.
- [Android] Going back from **Transfers** now takes you to **Queue**. Fixed **Transfers** ignoring your choice about deleting partial files when you stop a download.
- Help pages now open at the top even if you scrolled to the bottom of the previous one. If a link won't open, Porn Fetch lets you know.
- Fixed the status bar showing that work had finished while other requests were still running. Cancelling a task no longer looks like a connection failure.
- Reduced flickering for very short tasks and stopped the activity animation running when it's hidden.
- Fixed unrelated messages getting grouped together when they had different causes or offered different actions.
- Fixed **Copy** picking up the wrong message in **Recent activity**. **Clear** keeps new messages that arrived while you were reading the list.
- Fixed pop-ups interrupting setup or appearing over another question. Changing a setting back also cancels its pending restart prompt.
- Fixed late download notifications after you'd already returned to the app or turned notifications off. If one download in a group fails, the notification lets you know.
- [iOS] Fixed old permission prompts coming back after a restart and notification settings getting out of sync when you returned to Porn Fetch.

### Installing and Updating

- [macOS] Fixed **Open Porn Fetch** at the end of the installer failing to launch the app.
- Fixed the update window showing extra `#` and `*` characters. Headings, lists, bold text and links now display properly on desktop and mobile.
- Fixed updates running out of space partway through because Porn Fetch only counted the download itself. It now includes the extra copies needed during installation.
- If you're on **Beta** and one update channel is unreachable, you can still get a verified update from the other one. Porn Fetch warns you when the check was incomplete. A failed signature check still stops the update.
- Fixed a cancelled update starting the installer anyway. If you cancel before the download starts, you can still come back to the same offer.
- Smoothed out the update progress bar. Fixed temporary files piling up if the installer failed to launch. Cleanup leaves active updates and unfinished recovery files alone.
- [Android] Fixed some installation results appearing twice or getting missed if they arrived while Porn Fetch was starting up.
- [Desktop] If installing a new version of PocketBase fails, Porn Fetch keeps the working copy it uses for history and creator subscriptions.

### Translations

- Updated German, French, Spanish, Dutch, Brazilian Portuguese, Bengali, Hindi and Simplified Chinese. This includes the website instructions and warnings when importing a library.
- You can use English and keep your region's date format. Fixed Porn Fetch picking Simplified Chinese when your device was set to Traditional Chinese.
- If a translation is missing or damaged, Porn Fetch tries your next system language and keeps your saved choice.

### Command Line (CLI)

- Use `--version` or `-v` to see which version you have without opening the menu or checking for updates.
- **Diagnostics** in the menu defaults to offline checks. It asks before contacting websites and skips sample downloads. Use `--test-mode --filter offline` for local checks or `--test-mode --test-downloads` to try actual downloads.
- The CLI now flags conflicting options before it starts a batch. Fixed some numeric quality choices being passed to websites in the wrong format.
- Fixed one bad video throwing off the numbering, order and limits of a list, especially when several videos loaded at once.
- If a batch stops on an error, the pending list keeps the failed links and the ones it hadn't reached yet. Interrupting a batch gives the CLI time to save your progress.
- Fixed pausing while waiting for a website to respond. Cancelling a resume no longer starts the next download or removes the one you were trying to resume.
- Fixed resuming a video or photo album in a new location after the website changed its title or link. Individual links and videos from lists also get separate files when their titles match.
- Fixed photo albums saving error pages as pictures. The CLI checks the image and replaces empty files when you try again.
- Clearing unfinished downloads now leaves files you've replaced yourself alone. Damaged queue entries are kept for recovery while valid ones can still resume.
- Fixed unfinished files counting as complete. With history enabled, **Skip existing files** can now tell if a file has changed since you downloaded it. Turn that option off to download a fresh copy.
- Fixed a private video ending an account list or signing you out. If a session really has expired, only that account is affected.
- Fixed account lists looking empty when every item failed to load. If the connection drops partway through, you keep the items that loaded.
- Fixed two CLI sessions overwriting each other's tracked creators. A scan finishing late can no longer bring back a creator you removed.
- `--quality` and `--output` only apply to the current session. Changing another setting in the menu no longer saves them as your defaults.
- Fixed one CLI session undoing changes you made in another, including turning error reporting back on after you'd turned it off.
- Fixed damaged or newer settings and tracking files getting overwritten. The CLI explains what went wrong without printing your account or proxy details.
- Passwords, proxy details and license keys stay hidden as you type. If the terminal can't hide your input, the prompt cancels. You can keep, replace or clear an existing proxy.
- Filtering a list keeps your selections, including the ones you can't see. In multiple-choice lists without search, press `a` to toggle all items or `i` to reverse the selection.
- Press **F1** to read the full text of a long choice. **Home**, **End** and the page keys now stop at the right items. If a search finds nothing, pressing Enter no longer selects a hidden item.
- In plain text mode, type `/text` to filter, `/` to clear the filter or `/clear` to empty a text field. Fixed cancelling a prompt leaving typing hidden in your terminal.
- Fixed the progress display breaking when you resized the terminal. If the total size is unknown, you still see how much has been downloaded. Redirecting output to a file keeps the results without pages of progress updates.
- Use `--track-downloads` or `--no-track-downloads` for one run. Fixed `--stats` being unavailable when automatic tracking was turned off.
- For the standalone CLI, `self-update --check` shows the version and download size. Pressing Enter at the confirmation prompt declines the installation. Use `self-update --yes` for unattended installs.
- Fixed interrupted CLI updates leaving a mix of old and new files. Run `self-update` again to recover. Files you've changed are left alone, and the CLI tells you where to find the installation result.
