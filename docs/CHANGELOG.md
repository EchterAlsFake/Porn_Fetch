# 1.0
Initial Release

# 1.1
- Code refactoring
- Added Support for downloading a whole channel / user
- Fixed an Issue with the progress bar
- Fixed typo issues
- Fixed the output path issue
- Changed License to LGPLv3 (The reason for this is, that I am stupid and I used the wrong license. Creative Commons is not valid to be used for developing with Qt. I didn't know that, I am sorry...)

# 1.2
- Added additional stuff to the metadata function (Likes, Image URL, Tags)
- Added border colours for input fields

# 1.3
- Added Threading Modes
- Single: Downloads will be executed within the main thread, and the GUI won't respond to your actions if the download isn't finished.
- Multiple: Download(s) will be executed with separate Threads (QThreads). This is mostly intended for single downloads. You can use that function also for multiple downloads, but that will ruin the progress bar, because it will jump between the different videos.

# 1.4
- Changed UI (stackedWidget)

# 1.5
- Added CI 
- Made Readme.md and Build process simpler to understand

# 1.6
- Fixed 7 Bugs
- CLI is more stable
- Code refactoring
- Handling API timeout in Search function
- Created Security.md
- Created ROADMAP.md
- Created ISSUES.md
- Compiled Versions now compiled with Python 3.11.4


# 1.7
- Implemented an automated fix for the IndexError exception
- Improved overall code quality
- Split the code into multiple files, to be better readable 
- A lot of grammar fixes
- Added native support for Termux (See building from source : Android)
- Changed Qt Version from 6.5.1 to 6.5.2
- Changed Python version from 3.11.3 to 3.11.4
- Added automatic error reporting with Sentry.io
- Changed License to GPL 3
- Added CI/CD Actions for build and security checks
- Made the Readme.md A LOT more readable and more professionally
- Added license agreement script (implemented in 1.8)


# 1.8
- Implemented final License agreement
- Persistent settings (untested)
- Added Ubuntu to Install script
- Added installation script
- Added arch linux to install script
- Typo and grammar fixes
- Added Icons and images
- UI redesign
- Added some basic exceptions

# 1.9
- Fixed OS Error issue
- Added function to strip out special symbols in title, to prevent path issues

# 2.0
This release exists, but I don't remember the changes anymore.

# 2.1
- A complete new UI design
- UI is more fluent / flexible
- API updated to v3.1
- Thanks to Egsagons Update, most errors are fixed now
- Fixed Connection Error
- You can change the API language 
- You can change the UI language (only english supported now, see contribution for more)
- Added Keyboard shortcuts
- UI is much smaller now
- removed icons
- added more dependencies
- little bit code refactoring
- removed borders
- better windows support
- better automatic error handling
- included sentry reporting to more sections of the code
- added more filters, to prevent OS Error

# 2.2
- You can now log in with your PornHub Account
- You can now fetch your watched, liked, and recommended videos for your PornHub Account
- updated the CLI a little bit (not finished. It's my priority for the next release)
- API updated to v3.1-1
- a lot of typo fixes
- removed Security.md, because it was useless, and I don't really remember why I even added it
- added all files to the release page (thanks to Egsagon for telling me that I should do that :)

# 2.3
- fixed some issues...


# 2.4
- If you use the file / model - user - channel functionality, then the TreeWidget will be used
  to let you select the videos that you want to download instead of downloading everything
- fixed an issue in the termux build script
- API updated to v3.1-4
- You can now select if you want to have a delay or not (enabling it is recommended!)
- OS error is fixed (FOR REAL!)
- Sentry strips out sensitive information and now only the exception, lines of code, server name is reported
  (Although I need to still test that.)

The next update will focus more on features / compatibility to other systems.
I hope that most issues are now fixed.

# 2.5
- Added search filters
- Move settings to a new page of stacked Widget
- Added keyboard shortcut and some buttons for it
- API Updated to v3.2
- Added function for downloading the thumbnail
- Fixed an error with the metadata function
- Removed file logging
- Recoded CLI

# 2.6
- API Updated to v3.2.1
- Redesign of the settings widget
- removed some things from the roadmap
- added a connection error exception

# 2.7
- API Updated to v4
- Huge stability and performance boost
- fixed setting Delay not working issue
- fixed #4 connection error / model error

# Version 2.8 Update Notes

### New Features:
- Added support for HQPorner.com.
- Introduced dynamic colors for CLI.
- Added release progress tracking, now maintained in the [server checklist](https://pornfetch.to/checklist).
- Implemented help buttons for threading and "high speed" (previously known as Delay).
- Added user metadata and info functionality.
- Included a new logo.

#### Interface & Design:
- Rolled out the final app design.
- Integrated qt resource file for better icon handling.
- Improved stylesheet logic in the GUI (reduces code by approx. 1500 lines).
- Unified to a single tree widget for all functionalities.

#### Performance & Efficiency:
- Removed 'get_graphics' function, enhancing UI start speed and eliminating setup requirement.
- Adjusted "Delay" to "High Speed" for clearer understanding.
- Defaulting to maximum api requests possible for faster downloads
- API updated to v4.1

#### CLI Updates:
- Updated CLI to version 4.1.
- Entirely refactored CLI.
- Fixed issues with Termux CLI build.

#### Build & Integration:
- Improved dependency handling in the build script.
- Added support for iSH in the build script.
- Integrated kivy build with CI/CD.

#### Removals & Deprecations:
- Eliminated Sentry from the project.
- Deleted unnecessary files: DOWNLOADS.md, ISSUES.md.
- Discontinued transparency support.
- Modified several minor elements in various files.

#### Miscellaneous:
- Updated thumbnail download to align with PHUB v4.
- Note: This Readme has been crafted with assistance from ChatGPT for professionalism.

#### Android:
- API Update to PHUB v4.1 from py-3.9 branch using custom fork
- You can now just paste the URL from the clipboard
- You can now choose the output folder without needing to enter it in to the input line
- improved visual look and progressbar

# 2.9
- API updated to 4.1.3
- Added Enhancement request from #11 (Skips already downloaded videos...)
- huge Performance increase when downloading (thanks to Egsagon's threaded preset) 
- Added a Semaphore (only 4 threads at once -- less overload and less CPU burning)
- Added Avatar downloading 

# 3.0
#### Entire rewrite of Porn Fetch, the CLI, the Android App and the HQPorner API.


## GUI
- Entire rewrite of the Porn Fetch GUI (Graphical User Interface)
- The GUI is now fully resizeable and works on all screen sizes
- The GUI now supports translations in German, Chinese and French
- The GUI now has a sidebar which is simpler than v2.9
- There's a third progressbar which tracks the total progress of all PornHub videos being downloaded
- The Tree Widget can now provide more information over the videos. Author, title and duration
- The Progressbars now have a dark design
- The License widget has now a dark design too
- The header of the QTreeWidget now supports Dark Mode.
- Updated to new improved icons.
- Global usage of the tree Widget.


## Performance
- There are three threading modes for different use cases
- The semaphore has been fixed, and you can now decide how many videos can be downloaded simultaneously (1-6)
- Implemented a Threading class for listing model videos.
- Transitioned all Metadata methods to use threading.
- Optimized the 'check_if_video_exists' function for greater efficiency.
- Strengthened the robustness of the config file integrity checking logic.
- Porn Fetch is now built with Python 3.12 (Android still 3.10)

## GitHub Repository
- A lot better project structure
- The Readme now has a translation guide
- Optimized all readmes

## Code Optimization
- Removed unnecessary signals and completed slots
- Improved threading classes
- Refactored the user settings functions
- Enhanced structure of the Q Resource file.
- Stylesheets have been reorganized and divided into multiple sections for better management.
- Changed the strip title function to allow non UTF-8 characters to support other language alphabets
- Comprehensive rewrite of the Command Line Interface (CLI).

## Translations
- Added German
- Added French
- Added Chinese

## Scripts
- Removed iOS build script (Porn Fetch isn't working on iOS sadly)
- Added support for macOS in the build script
- Added support for Windows (separate build script)

## Issues / Bug Fixes
- Fixed an issue with the config file location creation

# Deprecations
- Threading is now ALWAYS on. You can't disable it, because I see no reason for it.
- Removed Searching Filters

## Features
- Added support for Eporner.com
- Added support for xnxx.com
- Added support for xvideos.com
- New directory system to organize videos by model in separate folders.
- Videos can now be shown in reverse order [#17](https://github.com/EchterAlsFake/Porn_Fetch/issues/17)
- You can now also download by model on HQPorner
- You can now download by category on HQPorner
- You can now download by Top Porn on HQPorner
- You can now download a random video on HQPorner
- You can now search for videos on HQPorner
- FFMPEG will now be automatically downloaded and installed if checked as threading mode

# Android
- The Android App is now exactly the same as Porn Fetch desktop
- The Android app is now based on PySide6
- The Android app now supports all* features as the Desktop App

* except the QFileDialog, but this is an Issue from Qt itself.

## Contributors

- [Egsagon](https://github.com/Egsagon) French translations
- [Joshua-auhsoj](https://github.com/Joshua-auhsoj) Chinese translations & Enhancement [#17](https://github.com/EchterAlsFake/Porn_Fetch/issues/17)

# IMPORTANT FOR ANDROID USERS

Since Android changed a lot on their storage permission system, apps must nowadays ask for read / write permissions
at runtime. 
<br>I can't do this for some [reason](). You can ONLY use Porn Fetch on Android if you have the shared Download folder. It would be in
<br> `/storage/emulated/0/Download` Porn Fetch will automatically check this and notify you if it doesn't work. 

This is also the reason why Porn Fetch uses an older Android SDK, because with a lower SDK level I can get around the 
<br> Permission system, but there's no guarantee that this works.

I tested it on Android 12 & 13 on two devices.


# 3.1

# Features / Improvements
- Added playlist support #20
- Added model for EPorner
- Error handling if wrong URL was entered
- Added Disclaimer to the License agreement
- Added more ui popups into the translations
- Updated **ALL** Stylesheets. The GUI now looks a LOT better
- implemented logic, so that user can't log in to PornHub without entering actual credentials
- Added searching support for EPorner
- Implemented update mechanism
- Implemented a factory reset for the settings
- Reimplemented back the client delay (optional)
- Redesigned settings widget
- Added get_by_category for EPorner
- Added a setting for specifying the workers and timeout in the threaded preset


# Bug Fixes / Issues
- Fixed an issue, where the settings were displayed, instead of the download tab
- Fixed total progress callback for processed videos in file mode
- Fixed the issue that the downloaded ffmpeg .zip wasn't deleted on windows
- Fixed callback progress for HQPorner
- Fixed the total progress for FFMPEG
- Fixed the FFMPEG type error #21
- Fixed individual progress for FFMPEG
- Fixed searching (result) limit
- Fixed total progress for loading objects and stuff
- Handling `Client.call failed after 4 attempts`
- Fixed an issue that video reversing is not working
- Fixed overflow error
- Progress now gets only updated all 0.5 seconds
- Some issues in the CLI

# Code related
- Renamed UI widgets so that they make more sense
- Improved the load style function
- Added code comments
- Code refactoring (refactored all Signals)

# Android
- [x] Fixed the threaded presets for Android (may or may not work...)


# 3.2

## New Features
- Disabled limits in the settings e.g., the search limit
- You can now apply your own values for the timeout, max workers, delay and other network settings
- You can now export Video URLs from the tree widget directly into a file
- You can now stop loading video objects by clicking the button
- Porn Fetch is now able to install ffmpeg automatically for you. Go to the settings to do this.
- Added Searching support for xnxx
- Added Model support for xnxx
- Porn Fetch will now automatically write some metadata to the files and convert the .ts files into a valid .mp4 header file.
  (This requires FFmpeg. If it is not installed, it will be skipped.)

## Bug Fixes
- Fixed the Overflow Error
- Fixed logger debug / error connections (only relevant for local development with Android)
- Fixed several typo issues, e.g., #34
- Fixed some PHUB errors related to #33 #30 #27 #12 #4


## Other
- Rewrite of the README
- Rewrite of the CLI of Porn Fetch
- A lot of code optimizations

# 3.3

## New Features
- Porn Fetch supports discord rich presence (although it's optional and disabled by default)
- Porn Fetch now checks connection to all sites and lets you know if there was an error
- Untested support for macOS
- Added model support for xvideos
- You can now select a range of videos
- Added sorting to the tree widget
- Added searching support for files

## Bug fixes
- Fixed application tabbing
- Fixed the total progressbar showing no percent value after it is finished

## Other
- Huge code refactoring
- Added CI/CD build actions for all platforms
- Switched to Qt 6.7.0
- Improved terminal debug messages
- Reduced file size by over 70% on Windows and Linux
- Improved the tree widget
- Switched building to pyside6-deploy (nuitka)
- Improved visual appearance and startup time

## Deprecations
- removed all metadata functionality from Porn Fetch, because it's useless and hard to maintain.

# 3.4

## New Features
- Added support for spankbang
- You can now choose between user uploads, featured videos or both of them when downloading from a PornHub model account
- You can now decide if already existing files will be skipped, or if the title will be slightly changed to download both of them
- Thumbnail of videos will be written into the mp4 file
- You can now automatically select all videos from an author by a certain name

## Design
- switched the sidebar to a top bar (looks better)
- removed the progressbars at the bottom, but added a second widget for it (more space)
- added a new button into the menu which can switch to the previous mentioned widget
- fixed the whole layout for the desktop application. 
- Video titles will now be shown in the progress report in the CLI

## Deprecations
- removed internet checks, because it triggers AV
- removed status bar at the top, because it's useless
- removed discord rich presence. I don't even remember why I added it :skull:

## Bug fixes
- Fixed a bug where you couldn't search on xvideos
- Porn Fetch now handles 2002 errors from PornHub (when a video is blocked in your region) Thanks #44 @WatsonSola
- Fixed several issues in the tag writing function (The thing that converts the video with ffmpeg)
- All APIs will now use infinite paging, so that always all videos until the defined search limit will be fetched
- Fixed playlist downloading
- Fixed file progress
- Fixed an issue where the semaphore wouldn't release in the CLI which makes downloading almost impossible, because
the thread is permanently locked
- Fixed the build scripts for Windows and Linux | Thanks @omar-st [Pull Request #48](https://github.com/EchterAlsFake/Porn_Fetch/commit/2d9cc2885c1383369020a5c26e957fe5cdf0f886) [Related Issue #46](https://github.com/EchterAlsFake/Porn_Fetch/issues/46)>

# 3.5

## New Features
- Support for missav.ws
- Support for xhamster.com (finally)
- macOS is now fully supported and functional (hopefully functional)
- You can now install Porn Fetch into your system (Windows, Linux)
- Proxy Support (very experimental!!!)
- Display thumbnails when searching
- High Performance download mode is now async and allows for much higher speeds while reducing CPU power (only XNXX, XVideos, xhamster, missav.ws)
- Re-implemented the internet and status checks, but in a better way
- Porn Fetch CLI now supports batch processing through arguments
- Porn Fetch CLI is now completely thread-safe and uses rich progressbar
- Porn Fetch CLI now also tracks the total progress with a separate bar
- Allow for optional tag writing
- Allow for different format converting e.g, mov and mkv
- When downloading a new video / loading in and videos are already downloading, the total progress will now be accounted for that
- Make an "evasion" / anonymous mode to hide Porn Fetch from your PC / Android device (Renames elements, so that people can't see you are using it)

## Bug fixes
- Fixed logging encoding error on Windows
- Fixed ffmpeg downloads
- Fixed the progress reporting on the file-read function
- Optimized the CLI and fix some of its errors (#61) (#62)
- Fixed issues with video length parsing
- Fixed output path issue in CLI
- Fixed HQporner / Eporner progress issue stopping at 99%
- Fixed get random video (HQPorner)
- Fixed image URLs for PornHub and improved logging
- Fixed an index issue in the tree widget:
 When a video was loaded in index 1 and a user checked the box for not clearing videos, the next loaded
 Video would have an index of 11, although it should have an index of 2
- Generally stabilized and improved Porn Fetch a lot


## Code improvements and design updates
- Fixed the Porn Fetch layout (this time really, I swear)
- Rename **ALL** UI elements to be more consistent and easier to handle within code
- Huge code refactoring
- improved the tag writing function (with exceptions)
- Generalized the backend Porn APIs to work more equally to optimize Porn Fetch to write lesser lines of code
- Improved code for the part when a video finished downloading
- Made a threading class for every function that could take more time than ~350 ms to prevent UI delays
- Reworked Porn Fetch buttons and some UI design

## Deprecations
- Removed support for Spankbang because the site blocks all requests with a 403 status code



# v3.6

### New Features
- Re-added `spankbang` support.
- Windows ARM support (experimental)
- Native macOS (`.dmg`) support
- Native Android (x64, aarch64, armv7) support
- Added optional processing delay for each video
- Enabled direct video downloading without manual selection in the tree widget
- Added ability to ignore specific exceptions ([#74](https://github.com/EchterAlsFake/Porn_Fetch/issues/74))
- Added ability to double-click a thumbnail to view it separately.
- Added option to change font size.
- Added thumbnail preview support when navigating with arrow keys.
- Added kill switch feature for proxy users.
- Added option to use video IDs as filenames ([#76](https://github.com/EchterAlsFake/Porn_Fetch/issues/76)).
- (CLI) Added automatic model download for new videos ([#78](https://github.com/EchterAlsFake/Porn_Fetch/issues/78)).
- Finalized proxy support

### Bug Fixes
- Fixed XNXX progress reporting.
- Fixed JSON decode error for EPorner.
- Fixed issue where XNXX would not search on the first page.
- Fixed `missav.ws` 403 errors.
- Fixed `spankbang.com` 403 errors.
- Fixed `TypeError` for invalid markup types.
- Fixed `missav.ws` "too long path" issue for mutagen metadata editing.
- Fixed thumbnails for HQPorner.
- Fixed error handling in CLI ([#74](https://github.com/EchterAlsFake/Porn_Fetch/issues/74)).
- Fixed total progress calculation across the application.
- Fixed thumbnail rendering entirely.
- Fixed URL session export feature.
- Fixed tools section layout.
- Fixed update check changelog display.
- Completely reworked and fixed the error reporting system.
- Restored Porn Fetch functionality on Android:
  - Implemented Android-compatible layout.
  - Fixed threading issues.
  - Resolved UI flickering and loading problems.

### Graphical User Interface
- Total progress calculation now displays actual progress instead of a loading animation.
- Completely reworked progress bar system.
- Progress bars are now dynamically generated instead of hardcoded.
- Fixed tab navigation.
- Published translation strings on Crowdin.

### Other Improvements
- Updated license agreement to be GPLv3 compliant.
- Reintroduced error/feedback reporting system using a privacy-focused server.
- Changed update checking to use a custom server instead of GitHub.
- Completely reworked batch processing features.
- Added support for more parameters when starting Porn Fetch ([#77](https://github.com/EchterAlsFake/Porn_Fetch/issues/77)).

### Code Optimizations
- Fixed and improved overall session handling of each API
- Fixed latency issues when updating progress bars.
- Migrated application from `QWidget`-based to `QMainWindow` + `stackedWidget` architecture.
- Improved failed segment retrying.
- Completely reworked settings handling.
- Improved "download from file" implementation.
- Enhanced translation handling.
- Improved installation process.
- Upgraded Python version from 3.11 to 3.13.

### CLI
- Fully reworked CLI.
- Added better support for Termux on Android.
- Fixed progress reporting in CLI.


And even more that I forgot here...


# 3.7

### New Features
- Added Video downloading support for YouPorn.com
- Support for XHamster shorts (moments)
- Added Pornstar, Channel, Searching support for YouPorn.com
- Added Playlist support for YouPorn.com
- Added Searching support for missav.ws
- Added Searching support for Spankbang.com
- Added Playlist support for xvideos.com
- Added Channel, Creator and Pornstar support for xvideos, spankbang and xhamster
- You can now track videos in a SQL database
- You can now change font size (actually)
- Screen reader support (in theory)
- You can now switch UI themes (experimental, still needs work)
- Increased scraping speed for all non-PornHub requests A LOT (seriously)
- You can now control how many pages and videos are fetched at the same time
- Http2 support 
- Brotli compression support

### Bug fixes
- Fixed CLI being stuck when file already exists
- Fixed AV1 decoding for XHamster
- Fixed m3u8 URL for XHamster 
- Fixed thumbnail display
- Fixed range selector widget
- Fixed 429 and 403 errors (mostly)
- Fixed PornHub pagination
- Fixed URL export function

### User Interface
- Completely new design (finally good)
- You can now select quality per video
- Font sizes scale correctly now, thanks to point size
  instead of pixels
- Redesigned the settings widget (compact now)
- Replaced radio buttons with QComboBoxes (much better)
- Improved QCheckbox visibility

### Internal code
- Massive rewrite of the network backend
- Much more consistent network requests and retrying
- automatic 429 bypass
- Improved proxy support
- SSL certificate will now be taken from the OS instead of certifi
- AND SO MUCH MORE!

### Deprecations
- Android support (it's just not good enough)
- File processing (I don't see the benefit) 

### Final words
This release comes with a lot of features, new supported websites,
a new UI design and a refactored backend.

But there are still problems. The CLI is almost untested,
The progressbar system is still inconsistent and the error reporting
too. The translations are also completely out of date and need
to be refactored. 



# 3.8
### New Features
- [GUI] Support for Linux arm64
- [CLI] Support for macOS x64, macOS arm64, Linux riscv64, Linux s390x, Linux ppc64le
- [GUI] Support for Android (native Kotlin App)
- Added support for xhamster's alternative "xhopen" domain
- Added Video support for beeg.com
- Added Video support for porntrex.com
- Added Video support for xfreehd.com
- Added Model / Channel support for porntrex.com
- Added Searching support for porntrex.com
- Your configuration values are now saved after an update
- Added automatic updating for macOS (natively, yes really 🔥)
- Added fully automatic auto updating for future builds
- You can now apply a custom template for the filename
- You can now resume downloads
- You can now actually stop downloads lol
- You can now choose quality for each download separately
- You can now choose between system's CA for SSL or Certifi's CA 
- Added a splashscreen for Windows devices
- Added loading screen

### Bug Fixes
- Fixed Windows Arm64 builds
- Fixed 403 missav error
- Fixed PornHub download issue
- Fixed PornHub thumbnail issue
- Fixed non utf-8 video titles to cause a crash on Windows CLI

### User Interface
- Added Italian translations (Thanks: @FatalPuppet)
- Added clear tooltips for most settings option to help understand
- You can also set a custom app name when installing Porn Fetch from the settings
- Infinite loading animation works better now
- Added 480p to quality selection (#98)
- Added an information dialog for the first run basically telling about all useful aspects of Porn Fetch
- QCombobox items have a correct size and the text isn't hidden anymore
- Changed UI to be smoother and more modern friendly
- Thumbnails are now fetched in a separate thread

### Code Optimizations
- Refactored `check_video` function to be faster and less redundant
- Switched (mostly) from configparser to QSettings for faster and native settings handling
- When installing Porn Fetch on Linux, the logo will not be downloaded and is embedded in the app
- Improved installation by using standardized paths, instead of hardcoded ones

### Other
- Fixed build scripts
- Improved building speed thanks to uv
- You can now select which tag / commit to build
- Unified macOS / Linux build into one file
- Updated build to Python 3.13.11 (All systems)
- Updated Qt to 6.10.2
- Updated Nuitka to 2.8.9
- Porn Fetch server supports IPv4 now and has an actual SSL certificate

### Deprecations
- Removed automated selection of videos
- Removed Internet checks entirely
- Removed default and ffmpeg download mode



# 3.9
### Website Support

- Added RedTube video downloads, public playlists, and pornstar, channel and amateur pages.
- Added Thumbzilla video downloads and pornstar, channel and amateur pages.
- Added Tube8 video downloads and pornstar, channel and amateur pages.
- Added EMPFlix video downloads and profile/pornstar pages.
- Added TNAFlix video downloads and profile, pornstar and channel pages.
- Added Eporner channel downloads. Pornstar downloads were already supported.
- Added PornHub Shorts downloads.
- Added support for XHamster `/users/` links that lead to a creator's video page.
- Added support for XVideos `/models/`, `/profiles/` and `/amateur-channels/` links, including profiles that redirect to channels. XVideos model and channel downloads were already supported in 3.8.
- Added support for `xhamster.desi`, XNXX's `xnxx.es`, `xnxx-ru.com`, `xnxx-arabic.com` and `xnxx-india.com`, and Tube8's `tube8.fr` and `tube8.es` domains.
- [CLI] Added photo-album downloads for PornHub and XFreeHD.
- [CLI] Added profile/channel downloads for XHamster, SpankBang, YouPorn and Porntrex, alongside the five newly supported websites.
- [CLI] Added XVideos playlists and YouPorn collections alongside the existing PornHub playlist support.

### Website Fixes

- [PornHub] Fixed loading uploaded videos from regular user pages. Links ending in `/videos` or `/videos/upload` now select the correct video list.
- [PornHub] Fixed model links that redirect to pornstar pages, and video links copied from embedded players.
- [XHamster] Fixed Shorts/Moments downloads after changes to the website. Fixed missing durations on later videos in a profile list and incorrect Full HD/4K detection.
- [XVideos] Fixed loading profile video lists and their later pages. Fixed broken video links taken from profile lists and titles displaying HTML codes such as `&amp;`.
- [XVideos] Loading video details now uses the uploader name from the video page when available, avoiding an extra profile request for each video.
- [XNXX] Fixed broken video links taken from profile lists, loading video details from newer page layouts, and crashes on empty profiles.
- [Eporner] Fixed German video links using `/porno-video/` and pornstar links using `/pornostar/`. Fixed missing quality choices and selecting a download link for the wrong video codec.
- [YouPorn] Downloads can now use a direct MP4 file when no segmented stream is available. Fixed loading collections with missing details and collection links containing the website address twice.
- [Beeg] Fixed downloads after changes to Beeg's video API. Fixed links copied from tag pages and video IDs ending in zero.
- [Porntrex] Fixed downloads whose MP4 links contain access tokens. Fixed loading later pages of model and channel videos.
- [XFreeHD] Fixed missing quality choices and crashes when videos have missing duration/rating details or are private.
- Fixed loading video-tab links on PornHub, XNXX and XVideos, such as links ending in `/videos/best/0`, without treating them as a separate profile.
- Fixed later-page links losing sort/filter settings or adding a second page number on PornHub, XHamster, XNXX, XVideos, Eporner, SpankBang, YouPorn and Porntrex. Video links loaded from lists on these sites also keep the source domain, including localized and mirror domains.
- Unsupported search pages, profile directories and photo/GIF tabs now show a clear error instead of being opened as video links.

### Downloads

- [Desktop] Rebuilt the download list with quality, status, progress and Start/Stop/Resume controls for each video.
- [Desktop] You can now remove waiting, queued and active downloads from the list. Removing an active download stops it first and leaves other downloads running.
- [Desktop] Added an option to remove completed downloads from the list automatically. Their download history is kept if tracking is enabled.
- [Desktop] Fixed selection and Download Selected acting on the wrong video after rows were added or removed.
- Improved Stop/Resume so downloaded parts are reused. Direct-file downloads no longer restart at byte zero when the server supports resuming.
- Renamed the temporary-file option to **Cleanup on stop** and added help beside it. Leave it off to keep partial downloads for Resume; turn it on to delete them and start fresh next time.
- Direct-file downloads can now download several parts at once when the server supports it. The download speed limit also applies to these transfers.
- Fixed completed downloads keeping large amounts of temporary data in memory. Temporary download parts are released after completion.
- Failed transfers now show as failed and can be retried, instead of sometimes being marked complete.
- Stopping a queued download now removes it from the queue immediately. Repeated Start clicks no longer queue the same download several times.
- Changes to the number of parallel downloads take effect when the current downloads finish.
- Improved joining downloaded video parts, conversion progress and handling of streams with unusual timestamps.
- [Windows] Fixed MP4 conversion and metadata writing failing when the app was opened from Explorer or the Start Menu. FFmpeg no longer opens an extra console window.
- Fixed video lengths being converted twice and displayed with the wrong duration.
- [Desktop] Closing the app now saves unfinished downloads. They return as paused when you reopen it; click Resume to continue. The output path, selected quality and reusable progress are kept.

### Filters and Filenames

- [GUI] Added filters for title, author and tags using regular expressions, plus minimum/maximum length, highest available quality and publication dates. You can combine the filters.
- [GUI] Text filters ignore upper/lower case. A tag filter can match any one tag, and date ranges include both selected days.
- [GUI] Added Start/End positions to choose a section of a profile or playlist before filtering. For example, 10 to 20 includes both videos 10 and 20.
- [GUI] Added 144p to the quality filter and fixed the 4K filter to mean 2160p.
- Invalid filters, dates, ranges and filename templates now show an error before loading videos.
- Improved custom filenames. The **Options** dialog explains `$title`, `$author`, `$video_id`, `$index`, `$publish_date`, `$length`, `$output_path` and `$$` for a dollar sign.
- `$index` keeps the video's original position in the source list, even when other videos are filtered out or removed.
- Fixed filenames containing foreign alphabets, emoji, slashes, Windows-reserved names, trailing dots/spaces or very long titles. Titles and author names can no longer accidentally create folders; folders deliberately written into your template still work.
- Titles and author names are now shown as written on the website. Only the saved filename has characters replaced when needed.
- Fixed missing `.mp4` extensions when a title contains dots, and a video titled `~` being saved to the home folder.

### Account Login

- Added XHamster login with username/password or an imported desktop browser session. You can load liked videos and account playlists.
- Added XVideos login with session tokens or an imported desktop browser session. You can load Watch Later, history and liked videos. XVideos password/CAPTCHA login is not supported.
- Added desktop browser-session import for PornHub, including automatic username detection. Existing email/password login, watch history and recommendations remain available.
- Added PornHub subscription-feed and favorites actions.
- Browser-session import now checks that the website actually recognizes you as logged in. Expired cookies no longer produce a false successful login.
- Fixed XHamster liked videos showing recommendations instead of your liked list.
- Added a **How to login** dialog for each supported account website.
- Fixed account pages staying busy after a failed login, cancelled request or invalid playlist. Reaching the end of an account list no longer reports a missing later page as an error.

### User Interface and Settings

- Rebuilt the desktop interface in QML with a Material design, accent colors and light/dark themes. Appearance changes can be applied while the app is open.
- Added high-contrast light and dark themes.
- Added an optional glow around the window while the app is busy.
- Added **Recent activity** for messages and errors, plus optional system notifications. System notifications are off by default.
- Added detailed download errors with a **Copy text** button, making it easier to report a problem. You can read these without enabling online error reporting.
- Improved resizing, download-column spacing, settings alignment and scrolling with high-resolution mouse wheels. Fixed overlapping cards on the information page.
- Added scrollable help dialogs and connected the keyboard-shortcuts dialog.
- Improved app icons on Windows, Linux, macOS, Android and iOS.
- Fixed settings that were saved but not used, including logging, request retries, cache sizes, preparation delays and network options. Settings that need a restart say so.
- Added a first-run setup for the application license and optional error reporting. Completed steps are remembered across updates and preference resets.
- Replaced the in-app Supported Websites page with a link to [pornfetch.to/#websites](https://pornfetch.to/#websites).

### Download History and Statistics

- Rebuilt desktop download history using a local PocketBase database and added a statistics dashboard. Download history and statistics are now also available in the CLI.
- History now records completed, stopped and failed downloads, retries, and the model/channel/playlist they came from.
- Resuming or retrying updates the existing history entry instead of creating another completion record.
- History stays available after removing a video from the download list or restarting the app. **Refresh** now loads new database records.
- Fixed history being lost while moving the database folder during shutdown, and database startup failing with some automatically generated passwords.

### Networking and Privacy

- Rebuilt the entire network backend with asynchronous requests, allowing network work to run without blocking the interface.
- Added a desktop proxy setup/test dialog for HTTP, HTTPS and SOCKS proxies.
- Added encrypted DNS (DNS over HTTPS) with a backup resolver, Encrypted Client Hello where supported, and settings for browser fingerprints, HTTP versions and network interfaces.
- Added optional desktop SNI obfuscation modes to help with some network blocks. Strict mode requires administrator/root access and is available on supported Windows x64 and Linux systems.
- Added managed Tor routing: Off, updates/licensing only, or all app traffic including video downloads. The app starts Tor when needed and shows connection progress.
- If the selected Tor route fails, requests stop instead of silently using a direct connection. Links opened in your browser are outside the app's Tor route.
- Network setting changes can now be applied without restarting. Old connections are closed after replacement.
- Improved Anonymous Mode to hide sensitive video details and detailed error dialogs.
- Error reporting is optional. Basic reports leave out URLs, local paths and full error details; Full reports include detailed debugging information. Reporting stays off until you enable it.

### Automatic Updates

- Automatic updates are free on desktop, Android and CLI. No premium license is required.
- [Desktop] Installer-based copies now update through the Qt Maintenance Tool on Windows, Linux and macOS. This replaces the old macOS Sparkle updater.
- [Desktop] Added update download progress, release notes and an option to stop showing startup update dialogs. Manual update checks remain available.
- [Desktop] Updates now use the normal shutdown process to save the queue and close the history database before installation, reducing locked-file errors on Windows.
- [Desktop] The maintenance tool and app can update together in one run.
- [CLI] Added **Check for Updates** to the menu and `self-update --check`, `self-update` and `self-update --yes` for standalone binaries.
- [CLI] Update failures keep the previous files and recovery information. Fixed certificate errors in standalone update checks.
- [Android] Added APK update downloads with signature, file and package checks. Android still asks for installation permission and confirmation.
- Updates now check signed update information and downloaded files before installation. Interrupted update-file downloads can resume.
- Portable, source and package-manager installations still use their appropriate manual update method.

### CLI

- Rebuilt the terminal menus for downloads, profiles/playlists, accounts, settings, licenses, tracked models, history and statistics.
- The CLI now runs without Qt, including on headless systems and in Termux.
- Batch downloads accept multiple supported source URLs, with quality/output options and an option to continue after a failed entry.
- Added pause, resume and cancel controls, including paused downloads that can continue in a later CLI session.
- Reworked tracked-model scanning and the pending-download queue around the same website handling used by ordinary downloads.
- Added automatic discovery/installation of PocketBase for download history and statistics.
- Improved progress displays and errors for unavailable videos. Added offline checks and optional website/download diagnostics to help investigate problems.

### Android and iOS

- Replaced the old Kotlin Android app with a new QML interface for Android 9+, with phone/tablet navigation and download cards. Android remains experimental.
- Android asks you to choose a shared output folder. Completed videos are copied there automatically so other apps can open them, and the folder choice is remembered.
- Added Android APK builds for ARM64, ARMv7, x86_64 and x86, with signed release APKs.
- Added an iOS app for iOS 15+. The IPA needs re-signing for sideloading. License activation, downloading, MP4 conversion and playback have been checked on a non-jailbroken iPhone 7.
- Download history/statistics and desktop browser-cookie import are unavailable on Android. System notifications do not enable background downloads.

### Licensing

- Replaced the beta licensing system. Old beta keys no longer work; you can now paste a license key or import a license file in both GUI and CLI.
- Free use supports up to 720p, one active download, and the first five videos of a public model, channel or playlist. Account lists are exempt from the five-video limit.
- Premium unlocks higher qualities, parallel downloads and bulk downloads beyond that preview.
- Permanent Premium costs €29.99 once for up to ten active installations and includes all future versions, with no subscription or paid renewal. Activation and periodic validation remain required. After successful online validation, offline use is available for up to seven days.
- Changed the application license to the Porn Fetch Source-Available License 1.0. Copies of 3.8 released under the GPL keep their original license.

### Other

- Updated the desktop/CLI build environment to Python 3.15, Qt to 6.12 and Nuitka to 4.3.3, and updated the website libraries and shared downloader.
- Improved the Windows build script to install missing Git, C++ build tools and FFmpeg build dependencies automatically. Build errors stay visible and are saved to a log.
- Fixed macOS app-bundle packaging and Windows ARM64 build issues. Build scripts now show full compiler output and progress where available.
- Moved the website, update and application-service links to `pornfetch.to`.

### Removals and Known Issues

- Removed in-app keyword search, thumbnails and the Eporner tools screen.
- Removed support for HQPorner, MissAV and Porngo, and removed the old proxy kill-switch option.
- The interface is currently English-only. Translations and language selection are unfinished.
- Old filename templates using nested fields or format codes, such as `${author.name}` or `${publish_date:%Y}`, need updating to the placeholders listed under **Filters and Filenames**.
- Download history saved by 3.8 is not imported into the new database. The current importer only supports history from earlier 3.9 betas.
- The old `xhopen` domain is no longer accepted. Use an `xhamster.com` or `xhamster.desi` link.
- Windows x86 and Linux s390x/ppc64le builds are paused.
- SpankBang desktop downloads still need manual checking. Thumbzilla playlists have not been verified with a working public playlist.
- Public video lists from RedTube and Tube8 User pages are not confirmed working. Use their supported pornstar, channel or amateur pages.
- XFreeHD desktop downloads still need a follow-up check that Resume reuses the downloaded bytes correctly.
- Android device behavior, Android updates, packaged desktop/CLI updates, and Tor/Strict SNI behavior still need checks on their respective devices or networks. Desktop queue recovery covers normal close/reopen; recovery after a forced kill or power loss has not been tested.


# 3.9.1
- Fixed PornHub 410 Resource Gone Error

# 4.0
## Website support and downloads
- Added Porndoe videos, pornstar profiles and channels, using MP4 downloads.
- Added Pornhat videos, model profiles and channels, including supported localized
  domains and the pornhat.one alias.
- Added Bellesa videos, performers and channels, using measured HLS quality tiers.
- Added RedGIFs videos, users, niches and user collections. Still images are
  excluded from video listings; MP4 quality selection uses actual dimensions.
- Added Porn.com videos, collections, channels and pornstars, with page-type
  detection and external referral filtering before the free preview limit.
- Added YouJizz videos, numbered collections, directory-verified pornstar pages
  and user uploads. General keyword search remains unavailable.
- Updated provider APIs and shared pagination handling across existing providers.
  Supported full-listing scans traverse every page and surface incomplete scans.
- Improved PornHub recovery with bounded source refreshes, MP4 fallback, clearer
  exhausted-source errors and preservation of existing MP4 resume checkpoints.
- Added an offline Supported websites page on desktop and mobile with all 21
  providers, domain/name and capability filters, and supported-link guidance.

## Creator subscriptions

- Added persistent Creators subscriptions with source names, destinations, saved
  quality ceilings, manual scans and scan-on-startup.
- Added paged discovery results, status counts, scan progress and recent attempt
  history, distinguishing partial attempts from completed scans.
- Premium supports full archives and optional automatic downloading of new
  discoveries after the first successful baseline. The initial baseline does not
  automatically download the existing archive.
- Free users can scan, download and resume the same five preview videos per
  subscription at up to 720p. Rescans do not rotate the preview into a full archive.
- Creator jobs use the existing queue and preserve identity, quality, destination
  and HLS/MP4 checkpoints across normal close and reopen. Completed identities are
  shared between subscriptions; removing a subscription preserves downloaded files.
- Added proactive storage availability checks and repair guidance. Creators works
  independently of optional history recording; Android embeds PocketBase and keeps
  recovery state in private app data. iOS Creators remains unavailable.
- Improved Creators placement, controls, contrast and subscription defaults. New
  subscriptions use Best available; the first Premium GUI unlock sets global
  quality to Best available once and preserves later user choices.

## Media library and Jellyfin

- Added Premium desktop GUI and CLI export of NFO files, portable JSON metadata
  and artwork, with Alongside and Scene-folder layouts.
- Added metadata preview, dry-run, repair and retry for existing videos, including
  repair from saved JSON without downloading the video again.
- Added ownership checks that preserve manually edited sidecars unless replacement
  is explicitly requested, plus optional genre/studio mappings and settings help.
- Added optional Jellyfin library notifications, local-to-server path mapping,
  batched updates and separate notification retry. Notification failures preserve
  downloaded media and exported sidecars; credentials stay out of exported metadata.
- Applied anonymous-mode redaction to the new library and creator surfaces.
  Automatic library-sidecar export is not available in the mobile GUI.

## CLI

- Redesigned interactive menus with breadcrumbs, restored selections, keyboard
  navigation, searchable settings, validation and clearer progress presentation.
- Added compact narrow-terminal layouts and a plain numbered-menu mode for basic
  terminals, disabled color and non-interactive environments.
- Integrated creator workflows, library metadata commands and update-channel
  settings while retaining existing batch flags and configuration compatibility.

## Android, TV and Automotive

- Added TV launcher integration and a banner, optional touchscreen/Leanback
  requirements, larger TV text and screen margins.
- Added spatial D-pad navigation, visible focus, focused-item scrolling, lazy-list
  traversal, center/Enter activation and predictable Back/focus restoration.
- Added remote editing and adjustment modes for text, sliders and number controls;
  improved keyboard/remote access to setup, dialogs, Settings and download controls.
- Added page history and edge-swipe Back navigation, touch-aware focus policy and
  system-controlled portrait/landscape rotation with responsive layouts.
- Added a shared Downloads destination through MediaStore on Android 10+, including
  incomplete-copy cleanup and app-owned skip-existing checks. Android 9 still
  requires a working folder picker. Prepared jobs retain their saved destination.
- Added TV/car web-address dialogs and pasted license-file contents in Android
  Settings, reducing reliance on a browser or document picker.
- Added optional Android Automotive OS integration with vehicle UX restrictions,
  a restricted-use overlay, safe-area handling, larger shared controls and an
  explicit Car layout for generic head units.
- Added handling for delivered rotary encoder and directional events. Native OEM
  RotaryService FocusParkingView/FocusArea integration is not implemented; this
  does not provide Android Auto or CarPlay projection support.
- Fixed update installation after returning from unknown-source permission
  settings and preserved shared native file-observer callbacks.
- Added update download sizes and clearer APK byte progress. Android builds align,
  sign and verify APKs automatically, and packaging checks native ABI requirements.

## Stable/Beta updates and release packaging

- Added independently saved Stable/Beta preferences in GUI and CLI. Stable receives
  Stable releases; Beta receives the newest eligible Stable or Beta release without
  downgrading. Existing preferences migrate to Stable; fresh installs follow the
  build's channel.
- Added channel-specific signed desktop, CLI and Android feeds, pinned update
  offers and channel/identity verification. Normal desktop discovery no longer
  falls back to unsigned release information. iOS updates remain manual sideloading.
- Propagated a shared numeric version, channel, commit and timestamp through build
  artifacts, website catalogs and GitHub prerelease publication.
- Added scheduled renewal of Stable, Beta and legacy signed metadata while
  preserving payload identity and existing trust roots. Missing desktop feeds are
  skipped; invalid metadata and server errors still fail renewal.
- Preserved legacy Stable upgrade feeds and added authenticated expired-metadata
  recovery, immutable publication retries and resumable GitHub draft uploads.
- Added website APK re-signing with the release key, retaining identical bytes
  when an APK already has the correct signature.
- Added stamped wheel/source distributions and an installed-wheel CLI smoke check,
  requested experimental-build publication gates, checked PocketBase downloads,
  native Android notices and Windows executable version stamping.
- Updated Qt/Android native deployment recipes and bundled bindings, provider
  staging for iOS, dependency resolution, tests and release documentation.
- Fixed CI import lint, nullable Porn.com HTML attributes and a Creators access
  callback during GUI teardown.

## Translations

- Added Hindi
- Added Chinese (Simplified)
- Added Spanish
- Added German

# 4.0.1

- Removed the preset age cookies for PornHub, RedTube and Tube8.

# 4.1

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

# 4.2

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
