"""TUF-verified Android downloads. Installation is delegated to Android itself."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from tuf.ngclient import Updater

from .android_platform import android_private, platform_info
from .android_platform import is_android_device as is_android_device
from .release import ROOT_FILE, release_time
from .service_transport import ServiceFetcher
from .update_channels import (
    UpdateUnavailable,
    eligible_channels,
    select_offer,
    validate_channel,
    validate_release,
    version_parts,
)
from .update_feeds import lookup_target
from .update_io import require_space

REPOSITORY = "https://pornfetch.to/repo/android/"


def updater(settings, progress=None, *, channel="stable"):
    validate_channel(channel)
    repository = REPOSITORY + channel + "/"
    cache = android_private() / "verified-updates" / channel
    metadata, targets = cache / "metadata", cache / "targets"
    metadata.mkdir(parents=True, exist_ok=True, mode=0o700)
    targets.mkdir(exist_ok=True, mode=0o700)
    fetcher = ServiceFetcher(settings)
    fetcher.on_chunk = progress
    return Updater(str(metadata), repository + "metadata/", str(targets), repository + "targets/",
                   fetcher=fetcher, bootstrap=ROOT_FILE.read_bytes())


def check(settings, current, *, channel=None):
    info = platform_info()
    offers = []
    failure = None
    selected = channel or getattr(settings, "update_channel", "stable")
    for feed in eligible_channels(selected):
        client = updater(settings, channel=feed)
        try:
            target = lookup_target(client, "android/" + info["abi"] + ".apk", feed)
        except UpdateUnavailable as error:
            failure = error
            continue
        if target is None:
            continue
        custom = validate_release(target.custom or {}, feed)
        if custom.get("package") != info["package"] or custom.get("abi") != info["abi"]:
            raise ValueError("Android update does not match this application")
        if version_parts(custom["version"]) <= version_parts(current):
            continue
        offers.append({**custom, "release_timestamp": release_time(custom.get("release_timestamp")),
                       "download_size": target.length, "sha256": target.hashes["sha256"],
                       "source": "signed_android", "release_url": "https://pornfetch.to/download/android",
                       "changelog_format": "markdown"})
    return select_offer(offers, failure)


def prepare_install(settings, current, progress=None, cancel=None, offer=None):
    """Report APK bytes and the signed total; metadata traffic is excluded."""
    downloaded = 0
    total = 0

    def check_cancelled():
        if cancel is not None and cancel.is_set():
            raise InterruptedError("Android update cancelled")

    def on_chunk(size):
        nonlocal downloaded
        check_cancelled()
        if progress and total:
            downloaded += size
            progress(downloaded, total)

    check_cancelled()
    info = platform_info()
    offer = offer or check(settings, current)
    if offer is None:
        raise ValueError("No signed Android update available")
    client = updater(settings, on_chunk, channel=offer["channel"])
    target = client.get_targetinfo("android/" + info["abi"] + ".apk")
    if target is None:
        raise ValueError("No signed Android update available")
    custom = validate_release(target.custom or {}, offer["channel"])
    if custom["version"] != offer["version"] or target.hashes["sha256"] != offer["sha256"]:
        raise ValueError("The published update changed. Check for updates again.")
    if custom.get("abi") != info["abi"] or custom.get("package") != info["package"]:
        raise ValueError("Android update has the wrong identity")
    if version_parts(custom["version"]) <= version_parts(current):
        raise ValueError("The Android update is not newer")
    release_time(custom.get("release_timestamp"))
    total = target.length
    check_cancelled()
    private = android_private()
    # TUF keeps a verified target while the installer receives a private copy.
    require_space(private, 2 * total)
    if progress:
        progress(0, total)
    path = Path(client.download_target(target))
    check_cancelled()
    with path.open("rb") as source:
        target.verify_length_and_hashes(source)
    check_cancelled()
    destination = private / "pornfetch-update.apk"
    with tempfile.NamedTemporaryFile(dir=private, delete=False) as staged:
        temporary = Path(staged.name)
        try:
            with path.open("rb") as source:
                while chunk := source.read(1024 * 1024):
                    check_cancelled()
                    staged.write(chunk)
            staged.flush()
            os.fsync(staged.fileno())
            check_cancelled()
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
    return {"version": custom["version"], "abi": info["abi"]}


def request_install(command):
    """Publish only after the caller has successfully awaited preparation."""
    private = android_private()
    temporary = private / ".install-update.json"
    try:
        temporary.write_text(json.dumps(command), encoding="utf-8")
        os.replace(temporary, private / "install-update.json")
    finally:
        temporary.unlink(missing_ok=True)
