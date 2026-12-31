# Creator subscriptions

On desktop, the PocketBase component must be installed. Installer users can add
it through Maintenance Tool. Android APKs bundle the native runtime automatically.
Source runs can use the existing CLI
`--install-pocketbase` option or set `PORN_FETCH_POCKETBASE_BINARY` to an existing
executable. After first-use setup, the app proactively checks the runtime and opens
the local database. Add subscription stays disabled until that succeeds. Missing
or broken PocketBase is shown in the dashboard with platform-specific setup
instructions, selectable error details and **Check again**. Installer builds also
provide **Manage components**. No URL is needed to discover a missing dependency.
A retry applies migrations and checks the batch API before enabling Add.

The **Creators** page on desktop and Android follows supported creator, channel, performer,
playlist and collection URLs. Add a URL, name, output folder and quality. Source
type is resolved through the actual provider API. New subscriptions always default
to **Best available**, independently of the global quality setting. Editing an
existing subscription retains its saved quality. A first scan creates the local
catalogue; **Download all videos** queues new videos, resumes paused downloads and
retries failures across every catalogue page. Completed, ignored and active videos
are skipped. The detail progress bar shows completed videos out of the discovered
catalogue, excluding ignored videos, with active, queued and failed counts. These
counts cover all pages and do not change with the status filter. Each creator's
downloads follow the unfiltered library order, one video at a time, including
metadata preparation. Different creators can still download in parallel within
the configured worker limit. Use **Scan now** first to discover any newer uploads. Premium is
required for full creator archives, higher resolutions and automatic downloads.
Free users can scan, download, pause and resume five videos per subscription at
up to 720p. The same five membership identities remain eligible across rescans,
retries and relaunches, including ignored/completed entries. Free video pages and
counts show that preview; older Premium catalogues remain stored. The dispatcher
checks eligibility again and the existing engine receives a preview index 1–5,
so normal collection and quality gates still apply. Automatic queueing stays
Premium-only. Saved progress above 720p remains paused when using the trial.
Free discovery is explicitly labelled as a five-video preview. Each scan keeps the free/Premium mode it started
with, even if entitlement changes while it is running. A preview never establishes
a full-scan baseline.

The dashboard shows discovered video counts and page progress where the provider
exposes it, separate last-attempt/last-complete timestamps in local time, and the
latest ten scan attempts with trigger, outcome, completion time and errors. Page
counts are pages reached, not a promised remote total or a percentage.

PornHub subscriptions default to uploads. Some models alias `/videos/upload`
to `/videos` while publishing pagination links only under `/videos`. The shared
API (6.0.1 or later) accepts that change only when the response's canonical link
confirms the same profile. Porn Fetch calls the upstream API directly, with no
compatibility adapter. Distinct upload/public tabs retain their own routes.
This fixes first-page-only scans without changing saved identities or completed
states; run **Scan now** on an existing subscription to discover the remaining
videos. The opt-in live regression is
`python -m src.tests.pagination.pornhub_uploads`; on 2026-11-17 Porn Force matched
419 videos across 11 pages in exact source order, including creator discovery,
shared routing, page two and the partial last page.

**Scan when Porn Fetch starts** runs once per launch after first-use setup and
the initial entitlement check. **Scan now** performs another full traversal.
There is no periodic or closed-app scheduler. **Automatically download new videos**
is opt-in and applies to additions after the first successful full scan. An
incomplete initial scan does not establish that baseline.

Pause downloads before closing, or close normally and let the application stop
its writers. Interrupted transfers reopen paused; **Download all videos**
reuses their saved identifiers, filenames, selected quality and native checkpoints.
Changing subscription settings affects videos that have not yet been prepared.
Downloaded videos remain completed if a file is later deliberately moved/deleted.
Removing a subscription preserves files, history, and jobs shared with other
subscriptions. Ignoring a video applies to that subscription's membership.

A persistent Premium banner and subscription-dialog copy explain the trial and
full-archive limits. Details use separate colored status counters and labeled
quality/destination/scan-date cards, including human-readable quality names.
Creator buttons use 48-pixel minimum targets, larger text/padding and primary
colors with luminance-selected black/white text. They have animated hover/press
colors and a small scale change,
including highlighted buttons. Reduced motion and high contrast disable the scale
animation; keyboard focus remains visible.

When Premium becomes available, the GUI selects **Best available** (including
4K when offered) if you have no saved quality preference. If you already chose
a quality, your choice stays in place across unlocks and license refreshes.

## Quick startup checks and manual full verification

Desktop startup runs a **Quick check** in the background after setup and
PocketBase startup. For each distinct saved creator/history file, it compares
existence, size, nanosecond modification time and file identity with the metadata
saved by its last successful checksum read. Unix metadata change time is included
as well. Unchanged files need no content reads, individual record fetches or
database writes. Known checksum failures remain flagged even when their metadata
has not changed. Missing/unreadable files are checked again so restored files or
reconnected drives can recover.

New files, changed metadata and records missing trusted metadata are hashed against
the saved SHA-256 checksum. New tracked downloads save both checksum and metadata
after final tagging, avoiding another full read at the next startup. Libraries
from before metadata caching need one initial hash pass to populate the cache.
Existing files without a checksum receive an explicitly reported first baseline,
which cannot detect earlier corruption or prove the original download was valid.

CLI gallery history records point to whole album folders. File verification,
Move and Locate leave those folders and their history entries untouched.

**Full verification** is manual only: its button reads every file regardless of
metadata. There is no periodic full scan or automatic full-scan resume on launch.
**Quick check** can also be run manually, for example after restoring files from
Trash. Summaries distinguish files unchanged since the last checksum check from
files actually hashed. Metadata checks cannot detect content changes that leave
all observed metadata unchanged; use Full verification for that assurance.

Content hashing is sequential, limited to 64 MiB/s, and pauses during active
GUI downloads or library storage operations. It runs in asyncio's worker pool
with cooperative shutdown. Database updates are coalesced into batches of up to
100 records; unchanged records, including repeated missing-file verdicts, are
not rewritten. Before saving each batch, the verifier checks the file metadata
and affected records again under the library and history locks. If either changed,
the verifier skips that file. Run the check again after transfers finish. The UI
shows progress and pause status without blocking navigation.

Missing files and checksum mismatches become failed/attention records, correcting
completed counts. Mismatches retain the original expected checksum and are
labelled as possibly edited or corrupted. Verification never deletes, overwrites
or automatically downloads media. Restoring the original bytes and checking again
recovers completion. Expected hashes survive moves and exports; copied files get
their new metadata validated before the quick path can reuse it. Skip existing
files cannot accept a tracked file with a mismatching checksum as a new success.
Native mobile SAF/MediaStore files are not checked by this desktop verifier.
Downloads without a persistent creator/history record cannot be checked later.

## Moving files and migrating the library

Desktop **Creators** has **Import library** and **Export library** beside
**Add subscription** at the top of the page. Each opens its file chooser directly,
with no intermediate menu or duplicate Import/Export buttons. Cancelling restores
focus to the originating button. After a file is selected, a compact progress/result
dialog appears; importing also shows the required preview and merge/replace choice. Each creator has a separate **Move location…** dialog for relocation only,
which fills in that subscription's current folder.
Stop scans and pause downloads before a storage operation. Import additionally
requires an empty Downloads queue.

Choose an old root and a new root, preserving filenames and relative subfolders:

- **Move files** copies completed media and known NFO, manifest and poster
  sidecars. Choose separate folders and avoid symbolic links in the paths being
  moved. If the files change between preview and confirmation, preview again.
  The app checks each copy against the source bytes and any saved SHA-256
  checksum before updating paths. A mismatch stops the move and keeps the
  originals. Existing destination files are refused. All matching creator output
  paths, completed history paths, completed snapshots and subscription destinations
  are updated in one PocketBase transaction before originals are removed. If
  PocketBase cannot confirm the transaction, both copies stay in place. Check
  the recorded paths before retrying. If a source or destination changes during
  cleanup, the app keeps the corresponding original. The global output folder follows the move if it is under the old root. A progress
  bar remains visible at the top of the dialog throughout the move, with byte-based
  copying percentages and a persistent result/error display. The preview reports
  files missing at both locations; confirming **Move available files** moves the
  available media and marks missing records for retry, instead of aborting the
  whole move. Records are unchanged until confirmation. Choose **Download all
  videos** afterward to fetch missing media into the new destination. Files already
  at their exact expected new paths are relinked without another copy after the
  saved checksum is verified when available. The displayed
  destination updates as soon as new paths are committed, before cleanup and the
  completion notification. Partial
  downloads and their checkpoints remain at their original locations.
- **Locate moved files** verifies that every affected completed video exists
  under the new root, then updates the same saved paths without moving files.
  Use this after a file-manager move or after transferring files to a new computer.
  Old Windows paths can be relinked on a POSIX host as well. Filenames and relative
  subfolders must stay unchanged. Confirmation checks any saved checksums before
  committing paths. Older records without a checksum are checked for existence.

**Export PocketBase library** creates a ZIP containing a versioned `library.json`
manifest and a native PocketBase `pocketbase.zip` backup. The portable manifest
contains origins/history, subscriptions, video identities/statuses, memberships
and scan attempts. Video files, native download checkpoints, app preferences,
provider cookies and license activation are not migrated. The native snapshot
contains PocketBase's internal database/settings and authentication records too;
treat the entire archive as private. Export requires a new destination filename.
Native snapshots use the [PocketBase backup API](https://pocketbase.io/docs/api-backups/).

**Import library** previews incoming and existing counts. When subscriptions or
history already exist, the dialog offers **Merge**, **Replace** and **Cancel**:

- Merge matches subscriptions/origins/history by URL and creator videos by stable
  identity, remapping relations when IDs differ. It preserves local preferences
  and memberships. Completed records take precedence unless the local record
  has an active or paused transfer or a saved recovery snapshot.
- Replace replaces application library records and history. It leaves downloaded
  media, application settings and licensing untouched.

Both modes import data into the app's current schema; they do not execute schema
or migration code from the archive. Imported subscriptions have automatic
and startup scanning disabled, interrupted scans become cancelled, and imported
active downloads become paused without old device jobs/checkpoints. Imported
checksums remain available. The next Quick check reads the local files to verify
them before it can reuse their metadata. A failed
record transaction rolls back the whole import, including replacement deletions.
A native safety backup is retained in the active PocketBase data folder's
`backups/` directory before import or relocation. No restart is required. Move
video files separately, import the library, then use **Locate moved files** to
map old roots to the new computer's folders. Review destinations before enabling
scans or downloads. The management UI currently requires desktop filesystem
access; Android SAF/MediaStore relocation/import is not implemented.

## Storage and execution

`src/database/creators.py` adds subscriptions, scan attempts, shared video records,
memberships and a SQL counts view. The old draft schema is upgraded without
removing its records. The existing PocketBase tracker owns one shared process;
creator storage works when optional history recording is disabled. Its authenticated
loopback batch API commits up to 25 discoveries per transaction. The dashboard
requests twelve expanded membership rows per page.

Desktop startup uses the JavaScript runtime in the standard PocketBase build.
For a custom executable, use a build with JavaScript hooks and migrations enabled.
The app loads its own scripts from a temporary directory and passes a fresh
admin password through the child process environment. It checks the server's
startup identifier before signing in. If the process exits, the next request
can restart it. The client never automatically resends a write after losing
its response.

`src/shared/creator_library.py` persists identities before preparing downloads.
Scans restart from page one and reconcile membership; moving page numbers and
already-known first pages are never used as an early stopping rule. Scans preserve
partial discoveries when stopped or when a provider fails. A successful rescan
does not delete records absent from a moving remote listing.

`src/backend/creator_sources.py` uses fresh listing sessions with the existing
media transport, settings and provider cookies. `src/shared/creator_scans.py`
requests `pages="all"`, `start_page=1`, original order, listing-only loading and
strict errors. Exposed paginator summaries must report exhaustion. Provider
async-generator facades without a public summary use the strict all-pages contract;
errors are unwrapped and raised instead of being skipped. RedGIFs still images and
Porn.com outbound referral cards are excluded.

`src/backend/creator_bridge.py` exposes the library to QML. Selecting a page or
refreshing progress only updates the view. `creator_dispatcher.py` wakes when
work is queued, capacity changes or a worker finishes. It rechecks ownership
and pause state before claiming a video and starting a transfer. Up to twice
the parallel download limit can be in preparation or in the existing GUI
engine, with one active job per creator. It resolves player metadata at execution,
reconciles ordinary queue rows and completed history, and stores a local metadata
snapshot before transfer. Numeric subscription quality is a ceiling; it must not
be silently replaced by a higher global preference. Native completion is captured
before the engine removes its completed row. Fresh provider metadata is resolved
when a restored job resumes. Signed media URLs and cookies are never persisted.

`creator_download_state.py` combines progress events into bounded PocketBase
transactions and retries failed writes while the app runs. `creator_storage.py`
coordinates file verification, backups, imports, exports and relocation.

## Android runtime and resume

`native/pocketbase` embeds the same PocketBase 0.40.4 Go package used on desktop
as `libpornfetch_pocketbase.so`, with Android NDK r28c/API 28 builds for arm64-v8a,
armeabi-v7a (ARMv7), x86 (i686), and x86_64. `scripts/build_android.py` compiles the
selected runtime before deployment. Its helper automatically fetches a
SHA-256-verified Go 1.27.4 toolchain if needed. Go module checksums are committed.
The APK hook stages the library and dependency notices; publication checks require
both. Build outputs stay in `build/android-pocketbase/<ABI>/`. See the
[native build instructions](../native/pocketbase/README.md).

The embedded build uses PocketBase's custom `DBConnect` interface with
`mattn/go-sqlite3` compiled against Android libc, and excludes the default
modernc driver using `no_default_driver`. The latter's translated Linux code
issues raw x86_64 `lstat` calls rejected by app-process seccomp. Keep the build
tag and SQLite defensive-mode compiler flag when rebuilding. The same SQLite
files, migrations and connection PRAGMAs are retained.

`src/database/android.py` loads the extracted APK library through ctypes. The Go
server binds only an ephemeral loopback port, applies the same JavaScript
migrations and authenticates the existing Python client with a fresh startup
password. The tracker owns one instance shared by subscriptions. Android history
and statistics stay disabled; no replacement database is introduced.

Queue recovery used to be bound only for the desktop layout, while Creators had
no Android PocketBase service. Both missing connections are now implemented.
Android queue JSON and HLS/RAW state live in private application data, rather than
the system cache. Creator media is staged privately and exported through the
existing SAF/MediaStore helper. Each prepared job persists its destination URI,
job ID, quality and filename. Reopening restores paused rows and checkpoints;
changing the app's destination does not redirect an existing creator job. Choose
**Use current app download folder** in subscription settings to change future
jobs. Removing app data or explicitly clearing download files removes recovery
state. Android background execution remains subject to OS process/lifecycle limits;
this does not introduce a closed-app scheduler or foreground download service.

## Verification

Offline UI and scan-boundary checks:

```sh
.venv/bin/python -m unittest src.tests.unit.test_creator_scans src.tests.integration.test_creators_preview src.tests.integration.test_android_navigation
```

Actual PocketBase integration checks use disposable data directories and require
an explicitly supplied binary. They cover normal restart, interrupted/failed scans,
baseline/automatic behavior, shared membership, draft migration, database pagination,
real QML bindings and controlled transfer lifecycle events:

```sh
PORN_FETCH_TEST_POCKETBASE=/path/to/pocketbase .venv/bin/python -m unittest src.tests.integration.test_creator_library src.tests.integration.test_creator_bridge
```

The live runner uses isolated settings and disposable downloads. By default it
fully scans and rescans the Bellesa example channel. `--downloads` adds real HLS
and RAW files; `--resume` also stops each transfer and reconstructs the session
from PocketBase before resuming. Files are checked with FFmpeg and removed after
the run. Reports contain counts and outcomes, without signed media URLs.

```sh
.venv/bin/python -m src.tests.smoke.creators --pocketbase /path/to/pocketbase
.venv/bin/python -m src.tests.smoke.creators --pocketbase /path/to/pocketbase --resume
.venv/bin/python -m src.tests.smoke.creators --pocketbase /path/to/pocketbase --free --resume
```

2026-11-15 verification used released provider/base packages: the Bellesa fixture
reconciled 30 unique videos across a full scan/rescan. Bellesa HLS and RedGIFs RAW
transfers completed and passed media readability checks, including normal
pause/close/reopen/resume with stable job IDs and paths. A Porndoe fixture's media
server returned HTTP 403; that attempt remained failed and was not counted as a
successful transfer. For current pagination behavior, follow the provider
capabilities and continuation rules in this guide and the checked-out code.

The free creator trial was also exercised with the real engine: a five-video
Bellesa preview/rescan, Bellesa 720p HLS and RedGIFs 480p RAW completed, including
pause/close/reopen/resume with stable job IDs/paths and FFmpeg readability checks.
The repository/bridge test verifies exactly five native dispatches, a 720p ceiling,
rescan-stable membership, blocked sixth jobs and Premium-only automatic queues.

## Current limits

All four Android libraries were compiled from source and have 16 KiB ELF load
alignment. Native dlopen checks on the x86 Android TV API 36 and x86_64 Automotive
API 33 emulators applied real migrations, authenticated and committed 30 videos
through the batch API. The x86 check also stopped/reopened and retained all rows.
An isolated host test of the same Go bridge verifies Android tracker selection,
creator scans, private partial files/checkpoints and queue/destination recovery.
On 2026-11-17, full x86_64 Automotive API 33 APK startup exposed a SIGSYS during
database initialization that the earlier dlopen probes did not catch. Android
app-process seccomp rejected modernc's raw Linux `lstat` syscall. A rebuilt APK
using the C SQLite driver was installed over the existing app, preserving setup.
It opened the update dialog, enabled Creators and its Add subscription dialog,
closed normally and reopened successfully without a new native crash. Its
packaged library hash matched the rebuilt binary, and the host recovery test
passed. This verifies startup/reopening in the actual app sandbox, not real
Android media exports. ARM/ARM64 and x86 APK runtime testing with the replacement
driver remain pending. iOS Creators remains unavailable pending its native runtime;
the existing iOS downloader is unchanged.

The embedded host test is opt-in:

```sh
cd native/pocketbase
CGO_CFLAGS=-DSQLITE_DEFAULT_DEFENSIVE=1 go build -tags no_default_driver -buildmode=c-shared -o /tmp/pornfetch-pocketbase-host.so .
cd ../..
PORN_FETCH_TEST_POCKETBASE_LIBRARY=/tmp/pornfetch-pocketbase-host.so .venv/bin/python -m unittest src.tests.integration.test_android_pocketbase
```

For the manual feature check, add one small source, let its first scan finish,
start a download, pause, close normally and reopen. Confirm the library, progress,
quality and destination, then resume and verify playback in shared Downloads or
the chosen folder. Scan again and inspect recent attempts. Repeat once with
automatic downloads enabled after the baseline. A full Android APK rebuild is
required; replacing Python/QML files alone does not add its native library.

Provider availability still limits discovery. An advertised next page returning
404, a challenge, or an inaccessible feed remains incomplete, even if earlier
pages produced videos. Some Thumbzilla/Tube8 listings expose a page-101 boundary;
see the pagination audit. The dashboard never treats those failures as full
coverage. Normal close/reopen is supported; forced-kill/power-loss durability and
cross-device synchronization are outside this implementation.
