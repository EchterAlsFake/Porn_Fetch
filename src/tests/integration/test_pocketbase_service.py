"""Desktop service lifecycle against an explicitly supplied PocketBase binary."""
import asyncio
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from src.database import constants
from src.database.creators import COUNTS, MEMBERSHIPS, SCANS, SUBSCRIPTIONS, VIDEOS, CreatorRepository
from src.database.errors import PocketBaseError
from src.database.tracker import PocketBaseTracker

BINARY = os.environ.get("PORN_FETCH_TEST_POCKETBASE")


@unittest.skipUnless(BINARY, "Set PORN_FETCH_TEST_POCKETBASE to run desktop lifecycle checks")
class DesktopServiceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.tracker = PocketBaseTracker(self.root, binary_path=BINARY)
        self.addAsyncCleanup(self.tracker.close)
        service = self.tracker._service
        assert service is not None
        self.service = service

    async def test_simultaneous_starts_use_one_child_and_no_password_argument(self):
        old = self.root / "_porn_fetch_migrations"
        old.mkdir()
        extra = old / "999999999999_invalid.js"
        extra.write_text("throw new Error('unexpected migration')")
        password = "-disposable-test-password-with-leading-dash"
        with patch("src.database.service.secrets.token_urlsafe", return_value=password), \
                patch.object(self.service, "_spawn_server", wraps=self.service._spawn_server) as launch:
            clients = await asyncio.gather(*(self.service.start() for _ in range(5)))
        self.assertEqual(launch.call_count, 1)
        self.assertTrue(all(client is clients[0] for client in clients))
        process = self.service.process
        assert process is not None
        self.assertNotIn(password, str(process.args))
        self.assertTrue(extra.exists())
        self.assertTrue(clients[0].token)
        await asyncio.gather(self.service.stop(), self.service.stop())
        self.assertIsNotNone(process.poll())
        self.assertFalse(clients[0].token)
        with self.assertRaises(PocketBaseError):
            await clients[0].request("GET", "/api/health")
        self.assertFalse(self.service.is_running)

    async def test_collection_names_and_relations_match_the_bundled_schema(self):
        client = await self.tracker.open_database()
        names = (constants.ORIGIN_COLLECTION, constants.VIDEO_COLLECTION, constants.CREATOR_ITEM_COLLECTION,
                 SUBSCRIPTIONS, VIDEOS, MEMBERSHIPS, SCANS, COUNTS)
        schema = {}
        for name in names:
            collection = await client.request("GET", f"/api/collections/{name}")
            self.assertEqual(collection["name"], name)
            schema[name] = {field["name"]: field for field in collection["fields"]}
        self.assertEqual(len(schema), 8)
        for name in (constants.VIDEO_COLLECTION, VIDEOS):
            self.assertEqual(schema[name]["file_fingerprint"]["type"], "json")
            self.assertEqual(schema[name]["sha256"]["type"], "text")
        for name, field, target in (
            (constants.VIDEO_COLLECTION, "origin_iterator", constants.ORIGIN_COLLECTION),
            (MEMBERSHIPS, "subscription", SUBSCRIPTIONS),
            (MEMBERSHIPS, "video", VIDEOS),
            (SCANS, "subscription", SUBSCRIPTIONS),
        ):
            relation = schema[name][field]
            linked = await client.request("GET", f"/api/collections/{relation['collectionId']}")
            self.assertEqual(linked["name"], target)

    async def test_history_and_creator_references_reconnect_after_child_exit(self):
        client = await self.tracker.open_database()
        repo = CreatorRepository(client)
        await repo.enable_batches()
        source = await repo.create(SUBSCRIPTIONS, {"url": "https://example.test/creator", "provider": "example"})
        url = "https://example.test/clip"
        await self.tracker.record_download(url, "Original")
        process = self.service.process
        assert process is not None
        token = client.token
        process.kill()
        await asyncio.to_thread(process.wait, 5)
        with patch.object(self.service, "_spawn_server", wraps=self.service._spawn_server) as launch:
            saved, _ = await asyncio.gather(repo.get(SUBSCRIPTIONS, source["id"]), self.tracker.refresh_cache())
        self.assertEqual(launch.call_count, 1)
        self.assertIs(client, self.service.client)
        self.assertTrue(client.token and client.token != token)
        self.assertEqual(saved["url"], source["url"])
        self.assertEqual(self.tracker._videos[url]["title"], "Original")
        await self.tracker.record_download(url, "Updated")
        rows = await client.list_records("video_records")
        self.assertEqual([row["title"] for row in rows], ["Updated"])

    async def test_explicit_tracker_restart_does_not_return_a_dead_session(self):
        client = await self.tracker.start()
        process = self.service.process
        assert process is not None
        process.kill()
        await asyncio.to_thread(process.wait, 5)
        self.assertIs(await self.tracker.start(), client)
        self.assertTrue(self.service.is_running)
