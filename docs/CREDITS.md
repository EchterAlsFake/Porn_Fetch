# Porn Fetch 4.1.0 credits

Copyright © 2023–2026 Johannes Habel (EchterAlsFake)

Thank you to [Egsagon](https://github.com/Egsagon), whose original
[PHUB](https://github.com/Egsagon/PHUB) library made the first versions of
Porn Fetch possible, and to everyone who has contributed code, translations,
bug reports and ideas.

## Software used in 4.1

| Area | Projects |
| --- | --- |
| Application | [Python 3.15](https://www.python.org/), [PySide6 and Qt Quick](https://doc.qt.io/qtforpython-6/), Qt Quick Controls, QtAsyncio, Qt Linguist |
| Terminal | [Rich](https://github.com/Textualize/rich), [rich-argparse](https://github.com/hamdanal/rich-argparse), [Questionary](https://github.com/tmbo/questionary) |
| Websites and networking | [eaf-base-api](https://pypi.org/project/eaf-base-api/), [curl-cffi](https://github.com/lexiforest/curl_cffi), curl, [certifi](https://pypi.org/project/certifi/), [truststore](https://pypi.org/project/truststore/), [Tor](https://www.torproject.org/) |
| Account sessions | [browser-cookie3](https://pypi.org/project/browser-cookie3/), [chromium-reader](https://pypi.org/project/chromium-reader/), [cryptography](https://cryptography.io/), [keyring](https://pypi.org/project/keyring/), [python-fido2](https://github.com/Yubico/python-fido2) |
| Media and libraries | [FFmpeg](https://ffmpeg.org/) for remuxing and tags, [zlib](https://zlib.net/), optional [Jellyfin](https://jellyfin.org/) library notifications |
| History and creator subscriptions | [PocketBase](https://pocketbase.io/), [dbx](https://github.com/pocketbase/dbx), [SQLite](https://sqlite.org/), [go-sqlite3](https://github.com/mattn/go-sqlite3) in the embedded Android runtime |
| Settings and dates | [platformdirs](https://pypi.org/project/platformdirs/), [python-dateutil](https://dateutil.readthedocs.io/) |
| License checks and updates | [PyJWT](https://pyjwt.readthedocs.io/), [The Update Framework](https://theupdateframework.io/), [securesystemslib](https://github.com/secure-systems-lab/securesystemslib), Qt Installer Framework |
| Optional diagnostics and services | [GlitchTip](https://glitchtip.com/) receives opt-in reports. The separate emergency service uses [Starlette](https://www.starlette.io/) and [Uvicorn](https://www.uvicorn.org/). |

### Provider libraries

The [21 supported websites](WEBSITES.md) use the following unofficial Python packages.
Each link opens the corresponding package page.

[beeg](https://pypi.org/project/unofficial-api-for-beeg/) · [bellesa](https://pypi.org/project/unofficial-api-for-bellesa/) · [empflix](https://pypi.org/project/unofficial-api-for-empflix/) · [eporner](https://pypi.org/project/unofficial-api-for-eporner/) · [porn](https://pypi.org/project/unofficial-api-for-porn/) · [porndoe](https://pypi.org/project/unofficial-api-for-porndoe/) · [pornhat](https://pypi.org/project/unofficial-api-for-pornhat/) · [pornhub](https://pypi.org/project/unofficial-api-for-pornhub/) · [porntrex](https://pypi.org/project/unofficial-api-for-porntrex/) · [redgifs](https://pypi.org/project/unofficial-api-for-redgifs/) · [redtube](https://pypi.org/project/unofficial-api-for-redtube/) · [spankbang](https://pypi.org/project/unofficial-api-for-spankbang/) · [thumbzilla](https://pypi.org/project/unofficial-api-for-thumbzilla/) · [tnaflix](https://pypi.org/project/unofficial-api-for-tnaflix/) · [tube8](https://pypi.org/project/unofficial-api-for-tube8/) · [xfreehd](https://pypi.org/project/unofficial-api-for-xfreehd/) · [xhamster](https://pypi.org/project/unofficial-api-for-xhamster/) · [xnxx](https://pypi.org/project/unofficial-api-for-xnxx/) · [xvideos](https://pypi.org/project/unofficial-api-for-xvideos/) · [youjizz](https://pypi.org/project/unofficial-api-for-youjizz/) · [youporn](https://pypi.org/project/unofficial-api-for-youporn/)

### Build tools and platform work

- [uv](https://github.com/astral-sh/uv), Hatchling, Nuitka, PyInstaller, ordered-set, zstandard, patchelf and pywinpty support packaging on desktop.
- [Android](ANDROID.md) uses the Android SDK and NDK, Qt for Android, Buildozer, python-for-android, Cython, Go, Jinja2, pkginfo and tqdm.
- [iOS](iOS.md) uses Xcode, Qt for iOS and [iCepa Tor.framework](https://github.com/iCepa/Tor.framework) with C Tor, libevent and OpenSSL. macOS packages also use [LZ4](../LICENSES/LZ4.txt).
- GitHub Actions, Ruff, Pyright, coverage.py, pip-audit and actionlint support testing and builds. Qt Linguist and the optional OpenAI translation workflow support localization.

## Artwork

- [Lucide](https://lucide.dev/) supplies the settings icons and the recolored [user-round-star](https://lucide.dev/icons/user-round-star) artwork for Creators. Thanks to Lucide Icons and Contributors and the [Feather](https://feathericons.com/) contributors. See the [ISC and MIT notices](../LICENSES/Lucide.txt).
- Language flags come from [flag-icons](https://github.com/lipis/flag-icons) by Lipis and contributors, under the [MIT license](../LICENSES/FlagIcons.txt).
- The Bitcoin, Ethereum and Litecoin vectors come from [Simple Icons](https://github.com/simple-icons/simple-icons) under [CC0](../LICENSES/SimpleIcons.txt). Porn Fetch adds display colors.
- The [Monero Project](https://www.getmonero.org/press-kit) supplied the Monero artwork via Simple Icons. The [orange variant](../src/frontend/graphics/payments/monero.svg) retains [CC BY-SA 4.0](../LICENSES/Monero-CC-BY-SA-4.0.txt).
- The Porn Fetch logo was generated with ChatGPT. The [graphics directory](../src/frontend/graphics/) contains the launcher and splash artwork, [navigation symbols](../src/frontend/graphics/navigation/), [account icons](../src/frontend/graphics/accounts/) and other interface assets.

Package contents vary by platform. See the [dependency declarations](../pyproject.toml),
[third-party notices](../THIRD_PARTY_NOTICES.md) and the legal inventory supplied with
each build for versions, license texts and source information.

## Contributors
- [Egsagon](https://github.com/Egsagon) PHUB API & French Translations
- [RSDCFGVHBJNKML](https://github.com/RSDCFGVHBJNKML) Enhancement [#11](https://github.com/EchterAlsFake/Porn_Fetch/issues/11)
- Chinese (3.0) by [Joshua-auhsoj](https://github.com/Joshua-auhsoj) & Enhancement [#17](https://github.com/EchterAlsFake/Porn_Fetch/issues/17)
- [RonLar1132](https://github.com/RonLar1132) Enhancement [#20](https://github.com/EchterAlsFake/Porn_Fetch/issues/20) (Playlist Support), Enhancement [#28](https://github.com/EchterAlsFake/Porn_Fetch/issues/28) (Custom retry limit)
- [xxIndirect](https://github.com/xxIndirect) Enhancement [#32](https://github.com/EchterAlsFake/Porn_Fetch/issues/32)
- [efraxs](https://github.com/efraxs) Enhancement [#37](https://github.com/EchterAlsFake/Porn_Fetch/issues/37) (Range selecting and time sorting)
- [omar-st](https://github.com/omar-st) Pull Request / Enhancement [#46](https://github.com/EchterAlsFake/Porn_Fetch/issues/46) [#48](https://github.com/EchterAlsFake/Porn_Fetch/pull/48)
- [SShattered](https://github.com/SShattered) Enhancement [#81](https://github.com/EchterAlsFake/Porn_Fetch/issues/81) (Speed Limit)
- [efraxs](https://github.com/efraxs) Enhancement [#76](https://github.com/EchterAlsFake/Porn_Fetch/issues/76) (Video IDs as filename)
- [journeym](https://github.com/journeym) Enhancement [#74](https://github.com/EchterAlsFake/Porn_Fetch/issues/74) (Suppressing Errors)
- [Joly0](https://github.com/Joly0) Enhancement [#78](https://github.com/EchterAlsFake/Porn_Fetch/issues/78) (Model batch downloading)
- [FatalPuppet](https://github.com/FatalPuppet) Italian Translations [#100](https://github.com/EchterAlsFake/Porn_Fetch/issues/100)
- [HeathenSkwerl](https://github.com/HeathenSkwerl) Enhancement [#97](https://github.com/EchterAlsFake/Porn_Fetch/issues/97)

## Earlier versions and additional acknowledgements

Thanks to the authors of the earlier graphics and development tools. The
following historical credits include artwork retained in the repository.
Version 3.5 used [JetBrains Mono](https://www.jetbrains.com/lp/mono/).
The early iOS experiments used palera1n and Kitty-XZ’s Python builds.
[OneClick macOS Simple KVM](https://github.com/notAperson535/OneClick-macOS-Simple-KVM)
helped with macOS development.

- <a href="https://iconscout.com/icons/serveranalyse" class="text-underline font-size-sm" target="_blank">Serveranalyse</a> by <a href="https://iconscout.com/de/contributors/khulqi-dsgn/:assets" class="text-underline font-size-sm" target="_blank">Khulqi Design</a>
- <a href="https://iconscout.com/icons/list" class="text-underline font-size-sm" target="_blank">List</a> by <a href="https://iconscout.com/contributors/iyikon" class="text-underline font-size-sm" target="_blank">Iyikon ...</a>
- <a href="https://iconscout.com/icons/unread" class="text-underline font-size-sm" target="_blank">unread</a> by <a href="https://iconscout.com/contributors/bharat-icons" class="text-underline font-size-sm">Bharat Design</a> on <a href="https://iconscout.com" class="text-underline font-size-sm">IconScout</a>
- <a href="https://iconscout.com/icons/top-arrow" class="text-underline font-size-sm" target="_blank">Top Arrow</a> by <a href="https://iconscout.com/contributors/creative-studio" class="text-underline font-size-sm" target="_blank">Mian Saab</a>
- <a href="https://iconscout.com/icons/down-arrow" class="text-underline font-size-sm" target="_blank">Down Arrow</a> by <a href="https://iconscout.com/contributors/adamicons" class="text-underline font-size-sm">Adam Dicons</a> on <a href="https://iconscout.com" class="text-underline font-size-sm">IconScout</a>
- <a href="https://iconscout.com/icons/tick" class="text-underline font-size-sm" target="_blank">Tick</a> by <a href="https://iconscout.com/contributors/kolo-design" class="text-underline font-size-sm" target="_blank">Kalash</a>
- <a href="https://iconscout.com/icons/information" class="text-underline font-size-sm" target="_blank">Information</a> by <a href="https://iconscout.com/contributors/petai-jantrapoon" class="text-underline font-size-sm">Petai Jantrapoon</a> on <a href="https://iconscout.com" class="text-underline font-size-sm">IconScout</a>
- <a href="https://iconscout.com/icons/account" class="text-underline font-size-sm" target="_blank">account</a> by <a href="https://iconscout.com/contributors/anggaraputra" class="text-underline font-size-sm">Anggara Putra</a> on <a href="https://iconscout.com" class="text-underline font-size-sm">IconScout</a>
- <a href="https://iconscout.com/icons/tools" class="text-underline font-size-sm" target="_blank">Tools</a> by <a href="https://iconscout.com/contributors/adms-icon" class="text-underline font-size-sm" target="_blank">ADMS Icons</a>
- <a href="https://iconscout.com/icons/faq" class="text-underline font-size-sm" target="_blank">Faq</a> by <a href="https://iconscout.com/contributors/petai-jantrapoon" class="text-underline font-size-sm">Petai Jantrapoon</a> on <a href="https://iconscout.com" class="text-underline font-size-sm">IconScout</a>
- <a href="https://iconscout.com/icons/checkmark" class="text-underline font-size-sm" target="_blank">Checkmark</a> by <a href="https://iconscout.com/contributors/benjamin-j-sperry" class="text-underline font-size-sm">Benjamin J sperry</a> on <a href="https://iconscout.com" class="text-underline font-size-sm">IconScout</a>
- <a href="https://iconscout.com/icons/done" class="text-underline font-size-sm" target="_blank">Done</a> by <a href="https://iconscout.com/contributors/google-inc" class="text-underline font-size-sm">Google Inc.</a> on <a href="https://iconscout.com" class="text-underline font-size-sm">IconScout</a>
- <a href="https://iconscout.com/icons/progressbar" class="text-underline font-size-sm" target="_blank">Progressbar</a> by <a href="https://iconscout.com/contributors/vaadin-icons" class="text-underline font-size-sm">Vaadin Icons</a> on <a href="https://iconscout.com" class="text-underline font-size-sm">IconScout</a>
- <a href="https://iconscout.com/icons/exclamation-mark" class="text-underline font-size-sm" target="_blank">Information Sign</a> by <a href="https://iconscout.com/contributors/unicons" class="text-underline font-size-sm">Unicons Font</a> on <a href="https://iconscout.com" class="text-underline font-size-sm">IconScout</a>
- Download Icon by [Tutukof](https://iconscout.com/contributors/fersusart)
- Free [Settings Icon](https://iconscout.com/free-icon/settings-2856913) in Gradient Style By [Haca Studio](https://iconscout.com/contributors/boosticon)

Earlier releases also used requests, hqporner_api, hue_shift, colorama,
Python-Markdown, pypresence, ffmpeg-progress-yield, Mutagen, missav_api,
HTTPX, pywin32, PyAV, porngo_api and Chaquopy. Thank you to their authors.
