"""Creator persistence checks against an explicitly supplied, disposable PocketBase."""
import asyncio
import os
import tempfile
import unittest
from unittest.mock import patch

from src.database.creators import MEMBERSHIPS, SCANS, SUBSCRIPTIONS, VIDEOS, CreatorRepository
from src.database.tracker import PocketBaseTracker
from src.shared.creator_library import CreatorLibrary
from src.shared.provider_routing import route_url

BINARY = os.environ.get("PORN_FETCH_TEST_POCKETBASE")


@unittest.skipUnless(BINARY, "Set PORN_FETCH_TEST_POCKETBASE to run real PocketBase integration checks")
class CreatorLibraryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.folder = tempfile.TemporaryDirectory(prefix="creator-library-test-")
        self.tracker = PocketBaseTracker(self.folder.name, enabled=False, binary_path=BINARY)
        self.repo = CreatorRepository(await self.tracker.open_database())
        await self.repo.enable_batches()
        self.items = 30
        self.fail_scan = False
        self.gate = None
        self.gate_reached = asyncio.Event()

        async def scan(source, premium):
            for i in range(self.items):
                yield {"identity": f"bellesa:video:{i}", "provider": "bellesa", "url": f"https://www.bellesa.co/videos/{i}", "title": f"Video {i}"}
            if self.gate:
                self.gate_reached.set()
                await self.gate.wait()
            if self.fail_scan:
                raise ValueError("Advertised next page failed")
        self.library = CreatorLibrary(self.repo, scan)

    async def asyncTearDown(self):
        await self.library.close()
        await self.tracker.close()
        self.folder.cleanup()

    async def add(self, slug="sample"):
        url = "https://www.bellesa.co/channels/" + slug
        async def resolve(value):
            return route_url(value), value, "Channel"
        id = await self.library.save("", {"url": url, "name": slug, "folder": self.folder.name, "quality": "720p", "automatic": True}, resolve)
        return id

    async def finish(self, id):
        await self.library.scan_tasks[id]
        return await self.repo.get(SUBSCRIPTIONS, id)

    async def test_baseline_rescan_and_shared_video_identity(self):
        id = await self.add()
        source = await self.finish(id)
        self.assertTrue(source["baseline"])
        self.assertEqual((await self.repo.page(VIDEOS))["totalItems"], 30)
        self.assertEqual((await self.repo.page(VIDEOS, filter='status = "pending"'))["totalItems"], 0)
        self.items = 31
        self.library.scan(id)
        await self.finish(id)
        self.assertEqual((await self.repo.page(VIDEOS, filter='status = "pending"'))["totalItems"], 1)
        second = await self.add("another")
        await self.finish(second)
        self.assertEqual((await self.repo.page(VIDEOS))["totalItems"], 31)
        self.assertEqual((await self.repo.page(MEMBERSHIPS))["totalItems"], 62)
        await self.library.remove(second)
        self.assertEqual((await self.repo.page(VIDEOS))["totalItems"], 31)
        self.assertEqual((await self.repo.page(MEMBERSHIPS))["totalItems"], 31)
        self.assertFalse(self.tracker.enabled)

    async def test_download_all_queues_archive_and_preserves_skipped_rows(self):
        id = await self.add()
        await self.finish(id)
        members = [m async for m in self.repo.all(MEMBERSHIPS, filter=f'subscription = "{id}"')]
        for member, status in zip(members, ["paused", "failed", "completed", "downloading", "queued", "pending"]):
            await self.repo.put(VIDEOS, member["video"], {"status": status, "error": "Previous error"})
        await self.repo.put(MEMBERSHIPS, members[-1]["id"], {"ignored": True})
        await self.library.queue(id, "download")
        self.assertEqual((await self.repo.page(VIDEOS, filter='status = "pending"'))["totalItems"], 26)
        for member in members[:2]:
            video = await self.repo.get(VIDEOS, member["video"])
            self.assertEqual(video["status"], "pending")
            self.assertEqual(video["error"], "")
        for member, status in zip(members[2:6], ["completed", "downloading", "queued", "pending"]):
            video = await self.repo.get(VIDEOS, member["video"])
            self.assertEqual(video["status"], status)
            self.assertEqual(video["error"], "Previous error")
        self.assertEqual((await self.repo.get(VIDEOS, members[-1]["video"]))["status"], "new")

    async def test_cancel_reopen_replay_and_incomplete_scan(self):
        self.gate = asyncio.Event()
        id = await self.add()
        await self.gate_reached.wait()
        await self.library.cancel_scan(id)
        source = await self.finish(id)
        self.assertEqual(source["status"], "stopped")
        self.assertEqual((await self.repo.page(MEMBERSHIPS))["totalItems"], 30)
        self.gate = None
        self.fail_scan = True
        self.items = 32
        self.library.scan(id)
        source = await self.finish(id)
        self.assertEqual(source["status"], "incomplete")
        self.assertFalse(source["baseline"])
        self.fail_scan = False
        self.library.scan(id)
        source = await self.finish(id)
        self.assertEqual(source["status"], "complete")
        self.assertEqual((await self.repo.page(MEMBERSHIPS))["totalItems"], 32)
        await self.library.queue(id, "download")
        await self.library.close()
        await self.tracker.close()
        self.tracker = PocketBaseTracker(self.folder.name, enabled=False, binary_path=BINARY)
        self.repo = CreatorRepository(await self.tracker.open_database())
        self.library = CreatorLibrary(self.repo, None)
        await self.library.recover()
        self.assertEqual((await self.repo.page(VIDEOS, filter='status = "paused"'))["totalItems"], 32)

    async def test_watch_url_reuses_existing_embed_record_and_membership(self):
        source = await self.repo.create(SUBSCRIPTIONS, {
            "url": "https://www.youporn.com/channel/example", "provider": "youporn", "name": "Example",
        })
        old = {"provider": "youporn", "identity": "youporn:video:/embed/123", "url": "https://youporn.com/embed/123/"}
        await self.repo.remember_many(source, [old], "2026-01-01")
        video = (await self.repo.page(VIDEOS))["items"][0]
        await self.repo.put(VIDEOS, video["id"], {"status": "completed"})
        current = dict(old, identity="youporn:video:123", url="https://youporn.com/watch/123/")
        await self.repo.remember_many(source, [current], "2026-01-02")
        self.assertEqual((await self.repo.page(VIDEOS))["totalItems"], 1)
        self.assertEqual((await self.repo.page(MEMBERSHIPS))["totalItems"], 1)
        updated = await self.repo.get(VIDEOS, video["id"])
        self.assertEqual(updated["status"], "completed")
        self.assertEqual(updated["identity"], current["identity"])
        membership = (await self.repo.page(MEMBERSHIPS))["items"][0]
        self.assertEqual(membership["first_seen"], "2026-01-01")
        self.assertEqual(membership["last_seen"], "2026-01-02")

    async def test_repeated_discoveries_and_replays_leave_saved_progress_alone(self):
        source = await self.repo.create(SUBSCRIPTIONS, {
            "url": "https://www.bellesa.co/channels/replay", "provider": "bellesa",
        })
        item = {"provider": "bellesa", "identity": "bellesa:video:1", "url": "https://bellesa.co/videos/1",
                "id": "untrustedrow123", "job": "unexpected", "snapshot": {"progress": 90}}
        await self.repo.remember_many(source, [item, item], "2026-01-01")
        row, = (await self.repo.page(VIDEOS))["items"]
        self.assertNotEqual(row["id"], item["id"])
        self.assertFalse(row["job"])
        self.assertFalse(row["snapshot"])
        await self.repo.put(VIDEOS, row["id"], {"status": "paused", "job": "keep", "progress": 30})
        await self.repo.remember_many(source, [item], "2026-01-03")
        with patch.object(self.repo.client, "request", wraps=self.repo.client.request) as calls:
            await self.repo.remember_many(source, [item], "2026-01-03")
            await self.repo.remember_many(source, [item], "2026-01-02")
            self.assertTrue(all(call.args[0] == "GET" for call in calls.await_args_list))
        member, = (await self.repo.page(MEMBERSHIPS))["items"]
        self.assertEqual((member["first_seen"], member["last_seen"]), ("2026-01-01", "2026-01-03"))
        row, = (await self.repo.page(VIDEOS))["items"]
        self.assertEqual((row["status"], row["job"], row["progress"]), ("paused", "keep", 30))

    async def test_large_discovery_input_is_split_into_bounded_transactions(self):
        source = await self.repo.create(SUBSCRIPTIONS, {
            "url": "https://www.bellesa.co/channels/large", "provider": "bellesa",
        })
        items = [{"provider": "bellesa", "identity": f"bellesa:video:{i}", "url": f"https://bellesa.co/videos/{i}"}
                 for i in range(60)]
        await self.repo.remember_many(source, items, "2026-01-01")
        self.assertEqual((await self.repo.page(VIDEOS))["totalItems"], 60)
        self.assertEqual((await self.repo.page(MEMBERSHIPS))["totalItems"], 60)

    async def test_saved_native_short_id_cannot_claim_a_full_video(self):
        source = await self.repo.create(SUBSCRIPTIONS, {
            "url": "https://www.pornhub.com/model/example", "provider": "pornhub", "name": "Example",
        })
        old = {"provider": "pornhub", "identity": "pornhub:video:abc", "url": "https://pornhub.com/shorties/abc"}
        await self.repo.remember_many(source, [old], "2026-01-01")
        original = (await self.repo.page(VIDEOS))["items"][0]
        await self.repo.put(VIDEOS, original["id"], {"status": "completed"})
        short = dict(old, identity="pornhub:video:/shorties/abc")
        full = dict(old, url="https://pornhub.com/embed/abc")
        await self.repo.remember_many(source, [short], "2026-01-02")
        await self.repo.remember_many(source, [full], "2026-01-03")
        await self.repo.remember_many(source, [full, short], "2026-01-04")
        videos = {v["identity"]: v for v in (await self.repo.page(VIDEOS))["items"]}
        self.assertEqual(len(videos), 2)
        self.assertEqual(videos[short["identity"]]["id"], original["id"])
        self.assertEqual(videos[short["identity"]]["status"], "completed")
        self.assertEqual(videos[full["identity"]]["status"], "new")
        self.assertEqual((await self.repo.page(MEMBERSHIPS))["totalItems"], 2)

    async def test_duplicate_legacy_short_records_cannot_supply_a_full_video(self):
        from src.database.errors import PocketBaseError

        source = await self.repo.create(SUBSCRIPTIONS, {
            "url": "https://www.pornhub.com/model/example", "provider": "pornhub", "name": "Example",
        })
        old = {"provider": "pornhub", "identity": "pornhub:video:abc", "url": "https://pornhub.com/shorties/abc"}
        short = dict(old, identity="pornhub:video:/shorties/abc")
        for item in (old, short):
            await self.repo.create(VIDEOS, dict(item, status="completed"))
        with self.assertRaises(PocketBaseError):
            await self.repo.remember_many(source, [short, dict(old, url="https://pornhub.com/embed/abc")], "2026-01-02")
        self.assertEqual((await self.repo.page(MEMBERSHIPS))["totalItems"], 0)
        self.assertEqual((await self.repo.page(VIDEOS))["totalItems"], 2)

    async def test_transient_finalization_failure_is_retried_without_replaying_scan(self):
        from src.database.errors import PocketBaseError

        original = self.repo.client.request
        attempts = []

        async def request(method, url, *args, **kwargs):
            if url == "/api/batch" and args[0]["requests"][0]["url"].startswith(f"/api/collections/{SCANS}/"):
                attempts.append(args[0])
                if len(attempts) == 1:
                    raise PocketBaseError("interrupted")
            return await original(method, url, *args, **kwargs)

        with patch.object(self.repo.client, "request", side_effect=request):
            id = await self.add()
            source = await self.finish(id)
        self.assertEqual(source["status"], "complete")
        self.assertEqual(len(attempts), 2)
        self.assertEqual(attempts[0], attempts[1])
        self.assertEqual((await self.repo.page(SCANS))["totalItems"], 1)

    async def test_last_batch_failure_does_not_leave_scan_running(self):
        self.items = 1
        with patch.object(self.repo, "remember_many", side_effect=OSError("private path")) as save:
            id = await self.add()
            source = await self.finish(id)
        save.assert_awaited_once()
        run = (await self.repo.page(SCANS))["items"][0]
        self.assertEqual((run["status"], source["status"]), ("incomplete", "incomplete"))
        self.assertTrue(run["finished"])
        self.assertFalse(source["baseline"])
        self.assertEqual(source["scan_discovered"], 0)
        self.assertNotIn("private path", source["error"] + run["error"])

    async def test_queue_failure_preserves_baseline_for_next_scan(self):
        id = await self.add()
        original = await self.finish(id)
        self.items += 1
        with patch.object(self.library, "queue", side_effect=OSError("private detail")):
            self.library.scan(id)
            current = await self.finish(id)
        self.assertEqual(current["status"], "incomplete")
        self.assertNotIn("private detail", current["error"])
        self.assertEqual(current["last_success"], original["last_success"])
        self.library.scan(id)
        await self.finish(id)
        self.assertEqual((await self.repo.page(VIDEOS, filter='status = "pending"'))["totalItems"], 1)

    async def test_provider_error_is_not_saved_in_scan_history(self):
        async def broken(*args):
            yield {"identity": "bellesa:video:7", "provider": "bellesa", "url": "https://bellesa.co/videos/7"}
            raise RuntimeError("https://example.test/clip?token=private")

        self.library.scan_source = broken
        id = await self.add()
        source = await self.finish(id)
        run = (await self.repo.page(SCANS))["items"][0]
        for row in (source, run):
            self.assertEqual(row["status"], "incomplete")
            self.assertTrue(row["error"])
            self.assertNotIn("example.test", row["error"])
        self.assertEqual(run["discovered"], 1)

    async def test_cancel_during_batch_commits_once(self):
        entered, release = asyncio.Event(), asyncio.Event()
        write = self.repo.remember_many

        async def hold(*args):
            entered.set()
            await release.wait()
            await write(*args)

        with patch.object(self.repo, "remember_many", side_effect=hold) as save:
            id = await self.add()
            await asyncio.wait_for(entered.wait(), 5)
            task = self.library.scan_tasks[id]
            task.cancel()
            await asyncio.sleep(0)
            task.cancel()
            release.set()
            source = await self.finish(id)
        save.assert_awaited_once()
        self.assertEqual(source["status"], "stopped")
        self.assertEqual(source["scan_discovered"], 25)
        self.assertEqual((await self.repo.page(MEMBERSHIPS))["totalItems"], 25)

    async def test_draft_migration_preserves_existing_membership(self):
        import subprocess
        from pathlib import Path

        from src.database.constants import _SCHEMA_MIGRATION, CREATOR_MIGRATION, CREATOR_MIGRATION_NAME, MIGRATION_NAME
        with tempfile.TemporaryDirectory(prefix="creator-draft-upgrade-") as folder:
            migrations = Path(folder) / "draft"
            migrations.mkdir()
            (migrations / MIGRATION_NAME).write_text(_SCHEMA_MIGRATION)
            (migrations / CREATOR_MIGRATION_NAME).write_text(CREATOR_MIGRATION)
            (migrations / "202611150000_seed_draft.js").write_text('''
migrate((app) => {
 const source = new Record(app.findCollectionByNameOrId("creator_subscriptions"))
 source.set("url", "https://www.bellesa.co/channels/draft"); source.set("provider", "bellesa"); app.save(source)
 const item = new Record(app.findCollectionByNameOrId("creator_items"))
 item.set("subscription", source.id); item.set("identity", "123"); item.set("url", "https://www.bellesa.co/videos/123")
 item.set("title", "Retained draft"); item.set("status", "completed"); app.save(item)
}, (app) => {})
''')
            await asyncio.to_thread(subprocess.run, [
                BINARY, "migrate", "up", f"--dir={folder}", f"--migrationsDir={migrations}",
                f"--hooksDir={folder}/empty",
            ], check=True, timeout=15, capture_output=True)
            tracker = PocketBaseTracker(folder, enabled=False, binary_path=BINARY)
            try:
                repository = CreatorRepository(await tracker.open_database())
                rows = await repository.page(VIDEOS)
                self.assertEqual(rows["totalItems"], 1)
                self.assertEqual(rows["items"][0]["title"], "Retained draft")
                self.assertEqual(rows["items"][0]["status"], "completed")
                self.assertEqual(rows["items"][0]["identity"], "bellesa:video:123")
                self.assertEqual((await repository.page(MEMBERSHIPS))["totalItems"], 1)
            finally:
                await tracker.close()

    async def test_grouped_previews_and_dispatch_cross_partial_subscription_pages(self):
        sources = []
        for i in range(3):
            sources.append(await self.repo.create(SUBSCRIPTIONS, {
                "url": f"https://www.bellesa.co/channels/channel{i}", "provider": "bellesa", "name": f"Group {i}"}))
        sources.sort(key=lambda source: source["id"])
        for i, (source, size) in enumerate(zip(sources, [98, 112, 6])):
            for start in range(0, size, 20):
                await self.repo.remember_many(source, [
                    {"identity": f"bellesa:video:{i}-{n}", "provider": "bellesa",
                     "url": f"https://www.bellesa.co/videos/{i}-{n}"}
                    for n in range(start, min(start + 20, size))
                ], "2026-11-18")
            await self.library.queue(source["id"], "download")
        previews = await self.repo.preview_groups()
        pending = [video["id"] async for video in self.repo.pending_videos()]
        expected = []
        for source in sources:
            members = await self.repo.preview_memberships(source["id"])
            self.assertEqual([m["id"] for m in previews[source["id"]]], [m["id"] for m in members])
            expected.append((await self.repo.video_page(source["id"]))["items"][0]["video"])
        self.assertEqual(pending, expected)

    async def test_recovery_updates_every_record_across_database_pages(self):
        self.items = 120
        id = await self.add()
        await self.finish(id)
        await self.library.queue(id, "download")
        with patch.object(self.repo.client, "request", wraps=self.repo.client.request) as calls:
            await self.library.recover()
        writes = [call for call in calls.await_args_list if call.args[0] != "GET"]
        self.assertEqual([len(call.args[2]["requests"]) for call in writes], [100, 20])
        reads = [call.kwargs["query"] for call in calls.await_args_list if call.args[0] == "GET"]
        self.assertTrue(all(query["fields"] == "id" and query["skipTotal"] for query in reads))
        self.assertEqual((await self.repo.page(VIDEOS, filter='status = "paused"'))["totalItems"], 120)
        result = await self.repo.video_page(id, "paused", 2)
        self.assertEqual(len(result["items"]), 12)
        self.assertEqual(result["totalItems"], 120)

    async def test_scan_mode_is_fixed_at_start_and_progress_is_persisted(self):
        premium = False
        self.library.premium = lambda: premium
        gate = asyncio.Event()
        started = asyncio.Event()
        async def scan(source, full):
            started.set()
            await gate.wait()
            source["_progress"]["pages"] = 3 if full else 1
            for i in range(30 if full else 5):
                yield {"identity": f"bellesa:video:{i}", "provider": "bellesa", "url": f"https://bellesa.co/videos/{i}"}
        self.library.scan_source = scan
        async def resolve(url):
            return route_url(url), url, "Channel"
        id = await self.library.save("", {"name": "Mode fixture", "url": "https://bellesa.co/channels/mode", "folder": self.folder.name}, resolve)
        await started.wait()
        premium = True  # Activating during a preview must not establish a full baseline.
        gate.set()
        source = await self.finish(id)
        self.assertEqual(source["status"], "preview")
        self.assertFalse(source["baseline"])
        self.assertEqual(source["scan_discovered"], 5)
        self.assertEqual(source["scan_pages"], 1)
        gate.clear()
        started.clear()
        self.library.scan(id)
        await started.wait()
        premium = False  # A running full traversal still reports its true coverage.
        gate.set()
        source = await self.finish(id)
        self.assertEqual(source["status"], "complete")
        self.assertEqual(source["scan_pages"], 3)
        self.assertTrue(source["baseline"])
        attempts = (await self.repo.page(SCANS, sort="started,id"))["items"]
        self.assertEqual([(row["premium"], row["discovered"]) for row in attempts], [(False, 5), (True, 30)])


if __name__ == "__main__":
    unittest.main()
