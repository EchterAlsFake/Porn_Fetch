# Terminal interface

Start `python Porn_Fetch_CLI.py` or `porn-fetch-cli` without arguments to open
Home. `--interactive` also opens the menus. The CLI reads preferences from `settings.json`. It no longer imports
`config.ini` from the launch folder or executable directory. Those files stay
untouched. If you only have an INI file, review your network and output
settings before downloading. Older flat JSON preferences are saved in the
current format on first load.

`--quality` and `--output` apply to the current session. Changing another
preference in the menu leaves those saved defaults alone. Concurrent sessions
can save different preferences without replacing one another's edits.

If the CLI reports a damaged or invalid `settings.json`, it leaves the file
untouched. Correct the indicated field, using JSON booleans such as `false`
without quotation marks. To start over, close all CLI sessions and move the
profile to a private backup location before restarting. Review the new network
settings before making requests. Profiles can contain proxy credentials.

Home groups downloads, scraping, queues and saved jobs above administrative tools.
The compact header shows the version and current license status. Breadcrumbs show
the active feature. Returning from a tool restores the selected Home action;
settings categories and administrative menus also remember the selected item.

See [supported websites](WEBSITES.md) for accepted video, profile and collection
links and any current limitations.

## Diagnostics

Run `porn-fetch-cli --version` or `porn-fetch-cli -v` to print the installed
version without starting the wizard or checking for updates.

Open **Diagnostics** from Home. **Offline checks** is the default and runs
local tests without contacting providers. **Online provider checks** and
**All checks** ask for confirmation before contacting sites through the
session’s network settings. The wizard skips sample downloads.
Use `--test-mode --filter offline` for local checks from the command line
or `--test-mode --test-downloads` to include live sample downloads.

## Download history

Use **Statistics and history** to turn PocketBase tracking on or off. For a single batch run,
use `--track-downloads` or `--no-track-downloads`. Run `--stats` to inspect
saved results even when automatic tracking is disabled. The dashboard counts
the latest record for each media URL. Its success rate excludes paused,
cancelled and pending downloads.

With tracking enabled and PocketBase available, the CLI checks an existing
file against its saved checksum when the media URL and destination match.
If the checksum differs, the CLI leaves the file in place. Restore the original
or disable **Skip existing files** to download a fresh copy. Skipping a file
leaves its download history and saved checksum unchanged.

## Post-quantum key exchange

Choose **Settings → Network → Post-quantum key exchange**. The saved
`pq_mode` defaults to `prefer`. Use `auto` for library defaults or `strict`
to require verified TLS 1.3 with X25519MLKEM768. Missing settings default to DNS over
HTTPS with Applied Privacy, no fallback, and best-effort ECH. To switch providers, choose
**Settings → Network → DNS over HTTPS provider**. Changing the key exchange
mode preserves your saved resolver.

Use `--pq-mode strict` for one batch download, self-update or diagnostic
run without changing your profile. For example, the following command
checks the configured update feed without installing anything.

```sh
python Porn_Fetch_CLI.py self-update --check --pq-mode strict
```

Strict can block a video even if its website works. It also blocks proxy
connections and onion services. See the [network privacy guide](NETWORK_PRIVACY.md#post-quantum-key-exchange)
for DNS, Tor and compatibility details.

## Standalone CLI updates

Use `self-update --check` to see the available version and download size.
Run `self-update` to install a signed release. Press Enter to decline or
choose Yes to continue. For unattended installs, use `self-update --yes`.
Source and package-manager installations use their original installer.

With `--channel beta`, the CLI checks both Stable and Beta. If one feed is
unreachable, the CLI warns before offering a verified update from the other
feed. If it finds no newer release and a required check failed, it reports
the failure.

The CLI prints a path to `result.txt` when it starts the installer. Close the
CLI and check that file for the outcome. If installation was interrupted,
run `self-update` again to recover before checking for another release.
Recovery leaves files you changed in place. If it reports an incomplete
rollback, keep the update folder and its `previous` backups for review.
Later update runs can remove completed update folders after seven days.

## Keyboard navigation

- Up/Down or Tab/Shift+Tab moves through menus, skipping unavailable actions.
- Enter activates the selected item. Escape, Ctrl+C, Ctrl+D and Ctrl+Q cancel
  the current interactive prompt.
- Page Up and Page Down stop at the ends of the list. Home and End jump to the
  first and last available choices. Ctrl+N and Ctrl+P move one choice at a time.
- F1 opens the full label and description. Scroll with the arrow or page keys.
  F1, Escape or Enter returns to the highlighted item without selecting it.
- In multi-selection lists, Space toggles a row and Enter confirms the selection.
  In lists without search, `a` toggles all and `i` inverts the selection.
- In settings, typing filters names, descriptions, values and original configuration
  keys. Backspace revises the filter and Ctrl+U clears it. Enter has no effect
  when a search has no matches.

Settings opens a category list, including Video, Library export, Performance,
Network, Cache, Logging and Database. Search all settings spans every category.
Each row shows a short name and value. The help area below the list describes the
highlighted setting and shows its original key and value. Edits use the existing
validation and save behavior. Reporting choices open the full consent disclosure
where you can manage consent.

Proxy URLs and credentials stay hidden. Choose **Keep**, **Replace** or **Clear**
to edit an existing value. A blank replacement keeps the saved value. Account
secrets and license imports also use hidden input. These prompts require a
terminal that can hide your input and cancel if you pipe answers to the wizard.

## Small and limited terminals

Menus scroll within the available height and adapt when the terminal resizes.
At widths below 64 columns, multi-column tables become labeled records so values
remain readable. Download progress adapts as you resize the terminal. It keeps
byte, segment or item counts visible even when the total is unknown. Percentages
appear at 40 columns, the progress bar at 64, and speed and time remaining at 90.
Downloads reach 100% once the output has been verified.

Set `PORNFETCH_PLAIN=1` for numbered, line-oriented menus without cursor control or
color. This mode is also selected automatically for `TERM=dumb` and non-TTY input
or output. Use a number to select a row, comma-separated numbers for multi-selection,
`/text` to filter a list, `/` to clear the filter, or `b` to return. In multi-selection
lists, numbers replace the visible checks. Checks outside the filter stay selected.
Press Enter to accept all checks. Empty input keeps a text default. Use `/clear`
to empty a text field. Passwords treat `/clear` literally. EOF cancels a prompt.
`NO_COLOR` disables colors while preserving the visible selection pointer.
Plain and redirected batch output skips live progress updates and keeps the
per-item results.

## Presentation architecture and checks

`src/cli/terminal.py` owns styling, sections, responsive tables and loading messages.
`src/cli/terminal_progress.py` renders live progress using the same percentage
calculation as the GUI in `src/shared/download_progress.py`.
`src/cli/prompts.py` provides the prompt API, prompt_toolkit menus
and Questionary text, password and confirmation prompts. `src/cli/plain_prompts.py`
handles line input. Both modes use `src/cli/prompt_choices.py` for choices, filters
and checked rows. These modules stay independent of Qt.

Run the focused offline checks with the following command.

```sh
.venv/bin/python -m unittest src.tests.unit.test_cli_terminal src.tests.unit.test_terminal_rendering src.tests.unit.test_plain_prompts src.tests.unit.test_cli_wizard src.tests.unit.test_cli_services src.tests.unit.test_cli_self_update
```

The terminal checks exercise 32x8, 40x12, 60x18, 80x24 and 120x40 layouts,
scrolling, contextual help, resize, Escape, filtering, disabled choices, plain
prompts, complete configuration-key coverage and the existing service workflows.
Provider and licensing servers are not contacted by these checks.
