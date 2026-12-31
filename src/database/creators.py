"""Paginated PocketBase repository for creator subscriptions."""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from itertools import batched, groupby, islice

from src.shared.creator_urls import native_short_identity, stored_identity
from src.shared.media_identity import SHORT_ROUTES, legacy_identities

from . import constants, migrations
from .errors import PocketBaseError

SUBSCRIPTIONS = constants.CREATOR_COLLECTION
VIDEOS = constants.CREATOR_VIDEO_COLLECTION
MEMBERSHIPS = constants.CREATOR_MEMBERSHIP_COLLECTION
SCANS = constants.CREATOR_SCAN_COLLECTION
COUNTS = constants.CREATOR_COUNTS_VIEW
VIDEO_ORDER = "-first_seen,id"
VIDEO_PAGE_SIZE = 12
SCAN_BATCH_SIZE = 25  # Room for identity upgrades, video inserts and memberships.
BATCH_LIMIT = 100
MIGRATION_NAME, MIGRATION = migrations.CREATOR_LIBRARY
POLISH_MIGRATION_NAME, POLISH_MIGRATION = migrations.SCAN_PROGRESS


def now():
    return datetime.now(timezone.utc).isoformat()


def quoted(value):
    return json.dumps(str(value), ensure_ascii=False)


def record_id(namespace, value):
    # Deterministic IDs allow safe retries when a successful response was lost.
    return hashlib.sha256(f"{namespace}:{value}".encode()).hexdigest()[:15]


class CreatorRepository:
    def __init__(self, client):
        self.client = client

    async def page(self, collection, *, page=1, size=100, filter="", sort="", expand="", fields="", totals=True):
        query = {"page": page, "perPage": size, "filter": filter, "sort": sort, "expand": expand}
        if fields:
            query["fields"] = fields
        if not totals:
            query["skipTotal"] = 1
        return await self.client.request("GET", f"/api/collections/{collection}/records", query=query)

    async def all(self, collection, *, filter="", expand="", fields=""):
        # Keyset traversal stays correct when callers change a filtered status.
        cursor = ""
        while True:
            expression = filter
            if cursor:
                expression = f"({filter}) && id > {quoted(cursor)}" if filter else f"id > {quoted(cursor)}"
            response = await self.page(collection, size=100, filter=expression, sort="id",
                                       expand=expand, fields=fields, totals=False)
            rows = response["items"]
            for row in rows:
                yield row
            if len(rows) < 100:
                break
            cursor = rows[-1]["id"]

    async def enable_batches(self):
        async with self.client.batch_settings_lock:
            await self.client.request("PATCH", "/api/settings", {"batch": {
                "enabled": True, "maxRequests": BATCH_LIMIT, "timeout": 10, "maxBodySize": 2097152}})

    async def finish_scan(self, subscription, run, *, status, error, pages, discovered):
        """Publish both outcomes and the automatic-download cutoff in one transaction."""
        finished = now()
        result = {"status": status, "error": error}
        source = dict(result, scan_pages=pages, scan_discovered=discovered)
        if status == "complete":
            source.update(baseline=True, last_success=finished)
        history = dict(result, finished=finished, pages=pages, discovered=discovered)
        payload = {"requests": [
            {"method": "PATCH", "url": f"/api/collections/{SCANS}/records/{run}", "body": history},
            {"method": "PATCH", "url": f"/api/collections/{SUBSCRIPTIONS}/records/{subscription}", "body": source},
        ]}
        # Replaying the exact same PATCHes is safe even if only the response was lost.
        for attempt in range(2):
            try:
                await self.client.request("POST", "/api/batch", payload)
                return
            except (OSError, PocketBaseError):
                if attempt:
                    raise PocketBaseError("Could not save the scan result. Reopen the creator library to recover.") from None

    async def _video_records(self, items, requests):
        """Locate earlier identities and keep each record's membership and progress."""
        requested = {item["identity"] for item in items}
        keys = requested.copy()
        filters = []
        for item in items:
            key, url, provider = item["identity"], item["url"], item["provider"]
            keys.update(legacy_identities(key, url))
            if native := native_short_identity(provider, url):
                keys.add(native)
            elif provider in SHORT_ROUTES:
                # A short may still occupy the deterministic ID for this full video.
                filters.append("id = " + quoted(record_id("video", key)))
        filters.extend("identity = " + quoted(key) for key in sorted(keys))
        existing = {v["identity"]: v async for v in self.all(
            VIDEOS, filter=" || ".join(filters), fields="id,identity,provider,url")}
        for saved, row in list(existing.items()):
            current = stored_identity(row["provider"], row["url"], saved)
            if current == saved:
                continue
            if current in existing:
                # Never attach a new full-length video to a duplicate legacy short.
                if saved in requested:
                    raise PocketBaseError("Conflicting creator video records need review.")
                continue
            existing[current] = existing.pop(saved)
            requests.append({"method": "PATCH", "url": f"/api/collections/{VIDEOS}/records/{row['id']}",
                             "body": {"identity": current}})
        return existing

    async def remember_many(self, subscription, items, stamp):
        """Store each discovery once, keeping a normal scan flush transactional."""
        unique = {}
        for item in items:
            unique.setdefault(item["identity"], item)
        for group in batched(unique.values(), SCAN_BATCH_SIZE):
            await self._remember_batch(subscription, group, stamp)

    async def _remember_batch(self, subscription, items, stamp):
        requests = []
        existing = await self._video_records(items, requests)
        occupied = {row["id"] for row in existing.values()}
        video_ids = []
        for item in items:
            key = item["identity"]
            if key in existing:
                video_ids.append(existing[key]["id"])
            else:
                new_id = record_id("video", key)
                video_ids.append(record_id("video-full", key) if new_id in occupied else new_id)
        member_filter = f"subscription = {quoted(subscription['id'])} && (" + " || ".join(f"video = {quoted(id)}" for id in video_ids) + ")"
        members = {m["video"]: m async for m in self.all(
            MEMBERSHIPS, filter=member_filter, fields="id,video,last_seen")}
        for item, video_id in zip(items, video_ids):
            if item["identity"] not in existing:
                # Listings cannot supply record IDs, job ownership or saved progress.
                metadata = {k: item[k] for k in ("identity", "url", "provider", "title", "duration", "published")
                            if k in item}
                requests.append({"method": "POST", "url": f"/api/collections/{VIDEOS}/records", "body": {
                    "id": video_id, **metadata, "status": "new"}})
            member = members.get(video_id)
            if member:
                if member["last_seen"] < stamp:
                    requests.append({"method": "PATCH", "url": f"/api/collections/{MEMBERSHIPS}/records/{member['id']}",
                                     "body": {"last_seen": stamp}})
            else:
                requests.append({"method": "POST", "url": f"/api/collections/{MEMBERSHIPS}/records", "body": {
                    "id": record_id(subscription["id"], video_id), "subscription": subscription["id"], "video": video_id,
                    "first_seen": stamp, "last_seen": stamp}})
        if requests:
            await self.client.request("POST", "/api/batch", {"requests": requests})

    async def get(self, collection, id):
        return await self.client.request("GET", f"/api/collections/{collection}/records/{id}")

    async def find(self, collection, filter):
        rows = (await self.page(collection, size=1, filter=filter, totals=False))["items"]
        return rows[0] if rows else None

    async def put(self, collection, id, data):
        return await self.client.update_record(collection, id, data)

    async def create(self, collection, data):
        return await self.client.create_record(collection, data)

    async def delete(self, collection, id):
        await self.client.request("DELETE", f"/api/collections/{collection}/records/{id}")

    async def preview_memberships(self, subscription):
        # Keep the same five identities across scans, retries and relaunches.
        # Ignoring a preview item must not make a sixth item eligible.
        return (await self.page(MEMBERSHIPS, size=5, filter=f"subscription = {quoted(subscription)}",
                                sort="first_seen,id", expand="video"))["items"]

    async def video_page(self, subscription, status="", page=1, *, preview=False):
        filter = f"subscription = {quoted(subscription)}"
        if preview:
            members = await self.preview_memberships(subscription)
            filter += " && (" + (" || ".join(f"id = {quoted(m['id'])}" for m in members) or 'id = ""') + ")"
        if status == "ignored":
            filter += " && ignored = true"
        elif status:
            states = "video.status = " + quoted(status)
            if status == "pending":
                states = '(video.status = "pending" || video.status = "preparing" || video.status = "queued")'
            filter += f" && ignored = false && ({states})"
        return await self.page(MEMBERSHIPS, page=page, size=VIDEO_PAGE_SIZE, filter=filter, sort=VIDEO_ORDER, expand="video")

    async def _first_memberships(self, count: int, order: str, where: str):
        """Read a bounded prefix per creator without walking an entire large catalogue."""
        cursor = ""
        while True:
            result = await self.page(MEMBERSHIPS, size=100, expand="video", sort=f"subscription,{order}",
                                     filter=f"subscription > {quoted(cursor)} && ({where})")
            rows = result["items"]
            if not rows:
                break
            more = result["totalPages"] > 1
            for source, group in groupby(rows, key=lambda member: member["subscription"]):
                prefix = list(islice(group, count))
                # Repeat a truncated final group from the start on the next page.
                if more and source == rows[-1]["subscription"] and len(prefix) < count:
                    break
                cursor = source
                yield source, prefix
            if not more:
                break

    async def preview_groups(self):
        # Use the same stable identities as preview_memberships, including ignored rows.
        return {source: rows async for source, rows in self._first_memberships(5, "first_seen,id", 'id != ""')}

    async def pending_videos(self):
        where = 'ignored = false && video.owner = subscription && video.status = "pending"'
        async for _, rows in self._first_memberships(1, VIDEO_ORDER, where):
            yield rows[0]["expand"]["video"]

    async def update_videos(self, updates: dict[str, dict]):
        """Submit one bounded transaction. The caller retains the batch on failure."""
        await self._update_records(VIDEOS, updates)

    async def update_matching(self, collection, filter, data):
        """Patch interrupted jobs by ID without reading large download snapshots."""
        updates = {}
        async for row in self.all(collection, filter=filter, fields="id"):
            updates[row["id"]] = data
            if len(updates) == BATCH_LIMIT:
                await self._update_records(collection, updates)
                updates.clear()
        await self._update_records(collection, updates)

    async def _update_records(self, collection, updates):
        if updates:
            await self.client.request("POST", "/api/batch", {"requests": [
                {"method": "PATCH", "url": f"/api/collections/{collection}/records/{key}", "body": data}
                for key, data in updates.items()
            ]})
