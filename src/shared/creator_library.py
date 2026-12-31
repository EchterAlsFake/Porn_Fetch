"""Durable creator discovery and download intent, without Qt dependencies."""
from __future__ import annotations

import asyncio
from contextlib import aclosing
from pathlib import Path

from src.database.creators import (
    COUNTS,
    MEMBERSHIPS,
    SCAN_BATCH_SIZE,
    SCANS,
    SUBSCRIPTIONS,
    VIDEOS,
    CreatorRepository,
    now,
    quoted,
)
from src.shared.async_utils import wait_for_completion
from src.shared.creator_urls import identity, source_url
from src.shared.download_options import RESOLUTIONS
from src.shared.provider_parsing import parse_duration_seconds
from src.shared.public_media import first_media_value
from src.shared.public_media import listed_value as loaded

ACTIVE = {"pending", "preparing", "queued", "downloading"}
DOWNLOADABLE = {"new", "paused", "failed"}
CREATOR_QUALITIES = ("best", "half", "worst", *map(str, RESOLUTIONS))


def listing_item(route, video):
    url = str(video.url)
    title = str(loaded(video, "title", "") or "")
    raw_duration = first_media_value(video, "length_seconds", "duration", "length")
    parsed = parse_duration_seconds(raw_duration, route.provider)
    duration = ""
    if parsed is not None:
        minutes, seconds = divmod(round(parsed), 60)
        duration = f"{minutes}:{seconds:02d}"
    published = loaded(video, "publish_date", "")
    if published is not None and hasattr(published, "isoformat"):
        published = published.isoformat()[:10]
    return {"identity": identity(route.provider, url, loaded(video, "video_id")),
            "provider": route.provider, "url": url, "title": title,
            "duration": duration, "published": str(published or "")}


class CreatorLibrary:
    def __init__(self, repository: CreatorRepository, scan_source, *, changed=lambda: None, queued=lambda: None, premium=lambda: True, mobile=False):
        self.repo = repository
        self.scan_source = scan_source
        self.changed = changed
        self.queued = queued
        self.premium = premium
        self.mobile = mobile
        self.scan_tasks = {}
        self.scan_lock = asyncio.Lock()
        self.write_lock = asyncio.Lock()
        self.closing = False

    async def recover(self):
        active = " || ".join(f"status = {quoted(status)}" for status in sorted(ACTIVE))
        async with self.write_lock:
            await self.repo.update_matching(VIDEOS, active, {"status": "paused"})
            await self.repo.update_matching(SUBSCRIPTIONS, 'status = "scanning"', {"status": "stopped"})
            await self.repo.update_matching(SCANS, 'status = "running"', {"status": "cancelled", "finished": now()})

    async def subscriptions(self):
        premium = self.premium()
        counts = {r["id"]: r async for r in self.repo.all(COUNTS)} if premium else {}
        previews = {} if premium else await self.repo.preview_groups()
        result = []
        async for row in self.repo.all(SUBSCRIPTIONS):
            count = counts.get(row["id"], {})
            if not premium:
                members = previews.get(row["id"], [])
                count = dict.fromkeys(["new_count", "pending", "downloading", "paused", "failed", "completed", "ignored"], 0)
                count["total"] = len(members)
                for member in members:
                    status = member.get("expand", {}).get("video", {}).get("status", "new")
                    bucket = "ignored" if member["ignored"] else {"new": "new_count", "preparing": "pending", "queued": "pending"}.get(status, status)
                    if bucket in count:
                        count[bucket] += 1
            count["newCount"] = count.get("new_count", 0)
            row = dict(row, counts=count, scan=row.get("status") or "stopped", lastScan=row.get("last_scan") or "Not scanned yet")
            row["initials"] = "".join(p[0] for p in (row.get("name") or row["provider"]).split()[:2]).upper()
            result.append(row)
        return result

    async def save(self, id, values, resolve, *, skip_existing=False):
        adding = not id
        name = str(values.get("name", "")).strip()
        if not name:
            raise ValueError("Give this subscription a name.")
        folder = str(values.get("folder", "")).strip()
        if not folder:
            raise ValueError("Choose a download destination.")
        if self.mobile:
            if not (folder.startswith(("content://", "file://")) or folder == "mediastore:Download/Porn Fetch"):
                raise ValueError("Choose the Android download folder in Settings first.")
        else:
            folder = str(Path(folder).expanduser().resolve())
        quality = str(values.get("quality", "best")).removesuffix("p")
        if quality not in CREATOR_QUALITIES:
            raise ValueError("Choose a supported download quality.")
        url = source_url(str(values.get("url", "")))
        data = {"name": name, "folder": folder, "quality": quality,
                "startup": bool(values.get("startup", True)), "automatic": bool(values.get("automatic", False))}
        if data["automatic"] and not self.premium():
            raise PermissionError("Automatic creator downloads require Premium.")
        async with self.write_lock:
            if id:
                existing = await self.repo.get(SUBSCRIPTIONS, id)
                if url != source_url(existing["url"]):
                    raise ValueError("Add a new subscription to follow a different URL.")
                await self.repo.put(SUBSCRIPTIONS, id, data)
            else:
                # Check the normalized input before opening a provider session.
                if await self.repo.find(SUBSCRIPTIONS, f"url = {quoted(url)}"):
                    if skip_existing:
                        return None
                    raise ValueError("That source is already in your subscriptions.")
                route, canonical, kind = await resolve(url)
                if canonical != url and await self.repo.find(SUBSCRIPTIONS, f"url = {quoted(canonical)}"):
                    if skip_existing:
                        return None
                    raise ValueError("That source is already in your subscriptions.")
                row = await self.repo.create(SUBSCRIPTIONS, {**data, "url": canonical, "provider": route.provider,
                    "kind": kind, "mode": route.profile_mode or "videos", "status": "stopped"})
                id = row["id"]
        self.changed()
        if adding:
            self.scan(id, "initial")
        return id

    def scan(self, id, trigger="manual"):
        task = self.scan_tasks.get(id)
        if self.closing or (task is not None and not task.done()):
            return task
        task = asyncio.create_task(self._scan(id, trigger), name=f"creator-scan-{id}")
        self.scan_tasks[id] = task
        return task

    async def cancel_scan(self, id):
        task = self.scan_tasks.get(id)
        if task and not task.done():
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

    async def _scan(self, id, trigger):
        async with self.scan_lock:
            source = await self.repo.get(SUBSCRIPTIONS, id)
            stamp = now()
            premium_mode = bool(self.premium())
            progress = {"pages": 0}
            run_id = ""
            batch = []
            committed = 0

            async def begin():
                nonlocal run_id
                run = await self.repo.create(SCANS, {
                    "subscription": id, "trigger": trigger, "started": stamp,
                    "status": "running", "premium": premium_mode,
                })
                run_id = run["id"]
                await self.repo.put(SUBSCRIPTIONS, id, {
                    "status": "scanning", "error": "", "last_scan": stamp, "scan_pages": 0, "scan_discovered": 0,
                })

            async def flush():
                # Detach the batch before writing. Cancellation must never submit it twice.
                nonlocal batch, committed
                items, batch = batch, []
                async with self.write_lock:
                    await self.repo.remember_many(source, items, stamp)
                committed += len(items)

            outcome, error = ("complete" if premium_mode else "preview"), ""
            try:
                await wait_for_completion(asyncio.create_task(begin()))
                self.changed()
                last_update = asyncio.get_running_loop().time()
                stream = self.scan_source(dict(source, _progress=progress), premium_mode)
                async with aclosing(stream):
                    async for item in stream:
                        batch.append(item)
                        if len(batch) >= SCAN_BATCH_SIZE or asyncio.get_running_loop().time() - last_update >= .5:
                            await wait_for_completion(asyncio.create_task(flush()))
                            await self.repo.put(SCANS, run_id, {"discovered": committed, "pages": progress["pages"]})
                            await self.repo.put(SUBSCRIPTIONS, id, {"scan_discovered": committed, "scan_pages": progress["pages"]})
                            last_update = asyncio.get_running_loop().time()
                            self.changed()
            except asyncio.CancelledError:
                outcome = "stopped"
            except Exception:
                # Provider and storage errors can include signed links and local paths.
                outcome, error = "incomplete", "Could not finish scanning this source. Retry the scan."

            if not run_id:
                if outcome == "stopped":
                    return
                raise RuntimeError("Could not start the creator scan. Check the local database.")

            try:
                if batch:
                    await wait_for_completion(asyncio.create_task(flush()))
                if outcome == "complete" and source.get("baseline") and not self.closing:
                    current = await self.repo.get(SUBSCRIPTIONS, id)
                    if current.get("automatic") and self.premium() and not self.closing:
                        await self.queue(id, "automatic", since=source.get("last_success", ""))
            except asyncio.CancelledError:
                outcome, error = "stopped", ""
            except Exception:
                outcome, error = "incomplete", "Could not save or queue all discoveries. Retry the scan."

            try:
                finish = self.repo.finish_scan(id, run_id, status=outcome, error=error,
                                               pages=progress["pages"], discovered=committed)
                await wait_for_completion(asyncio.create_task(finish))
            finally:
                self.changed()

    async def queue(self, id, action, *, since=""):
        premium = self.premium()
        if not premium and action == "automatic":
            raise PermissionError("Automatic creator downloads require Premium. Try five videos manually at up to 720p.")
        states = DOWNLOADABLE if action == "download" else {"failed"} if action == "retry" else {"new"}
        filter = f"subscription = {quoted(id)} && ignored = false"
        if not premium:
            preview = await self.repo.preview_memberships(id)
            filter += " && (" + (" || ".join(f"id = {quoted(m['id'])}" for m in preview) or 'id = ""') + ")"
        if since:
            filter += f" && first_seen > {quoted(since)}"
        async with self.write_lock:
            updates = {}
            async for member in self.repo.all(MEMBERSHIPS, filter=filter, expand="video"):
                video = member["expand"]["video"]
                if video["status"] in states:
                    updates[video["id"]] = {"status": "pending", "owner": id, "error": ""}
                    if len(updates) == 50:
                        await self.repo.update_videos(updates)
                        updates.clear()
                        self.queued()
            if updates:
                await self.repo.update_videos(updates)
                self.queued()
        self.changed()

    async def download_index(self, subscription, video_id):
        """The normal engine rechecks this public-collection position at dispatch."""
        if self.premium():
            return 6
        for index, member in enumerate(await self.repo.preview_memberships(subscription), 1):
            if member["video"] == video_id and not member["ignored"]:
                return index
        raise PermissionError("The free creator preview includes five videos per subscription at up to 720p. Downloading the full library requires Premium.")

    async def remove(self, id, *, release_owner=None):
        await self.cancel_scan(id)
        async with self.write_lock:
            if release_owner is not None:
                async for member in self.repo.all(MEMBERSHIPS, filter=f"subscription = {quoted(id)}", expand="video"):
                    await release_owner(id, member["expand"]["video"])
            # Relations remove membership/scan records. Shared jobs and history remain.
            await self.repo.delete(SUBSCRIPTIONS, id)
        self.changed()

    async def close(self):
        self.closing = True
        tasks = [t for t in self.scan_tasks.values() if not t.done()]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
