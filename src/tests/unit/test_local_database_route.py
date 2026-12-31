"""Loopback database requests must stay on the device."""
import asyncio
import io
import threading
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError

from src.database.client import PocketBaseClient
from src.database.errors import PocketBaseError


class LocalDatabaseTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = PocketBaseClient("http://127.0.0.1:8000")

    def test_only_local_origins_can_receive_database_requests(self):
        for endpoint in ("http://example.test", "https://127.0.0.1.example.test", "file:///tmp/database",
                         "http://name@127.0.0.1", "http://127.0.0.1:65536", "http://127.0.0.1/path",
                         "http://127.0.0.1?key=value", "http://127.0.0.1#other"):
            with self.subTest(endpoint=endpoint), self.assertRaises(PocketBaseError):
                PocketBaseClient(endpoint)
        self.assertEqual(PocketBaseClient("http://[::1]:8000/").base_url, "http://[::1]:8000")

    async def test_invalid_api_paths_never_reach_transport(self):
        with patch("src.database.client.urlopen") as send:
            for path in ("@example.test/api/health", "//example.test/api/health", "/api/health\r\n"):
                with self.subTest(path=path), self.assertRaises(PocketBaseError):
                    await self.client.request("GET", path)
            send.assert_not_called()

    async def test_invalid_login_clears_previous_token(self):
        for body in ({}, {"token": None}, {"token": " "}, {"token": "header\nvalue"}):
            self.client.token = "old"
            with patch.object(self.client, "request", return_value=body), self.assertRaises(PocketBaseError):
                await self.client.authenticate("test@example.test", "disposable")
            self.assertFalse(self.client.token)

    async def test_http_errors_omit_body_and_query(self):
        data = io.BytesIO(b"private server details")
        error = HTTPError("http://127.0.0.1/api/health?filter=private", 403, "private", None, data)
        with patch("src.database.client.urlopen", side_effect=error), self.assertRaises(PocketBaseError) as raised:
            await self.client.request("GET", "/api/health", query={"filter": "private"})
        self.assertIn("403", str(raised.exception))
        self.assertNotIn("private", str(raised.exception))
        self.assertTrue(data.closed)

    async def test_unconfirmed_batch_is_never_treated_as_committed(self):
        body = {"requests": [{"method": "PATCH"}]}
        for payload in (b"", b"{}", b"[]", b'[{"status":400}]', b"null", b"\xff"):
            response = MagicMock(status=200)
            response.__enter__.return_value = response
            response.read.return_value = payload
            with self.subTest(payload=payload), patch("src.database.client.urlopen", return_value=response), \
                    self.assertRaises(PocketBaseError):
                await self.client.request("POST", "/api/batch", body)

    async def test_record_lookup_reads_one_row_without_counting(self):
        with patch.object(self.client, "request", return_value={"items": [{"id": "row"}]}) as request:
            saved = await self.client.find_by_url("videos", 'https://example.test/a"b')
        self.assertEqual(saved, {"id": "row"})
        request.assert_awaited_once()
        self.assertEqual(request.await_args_list[0].kwargs["query"], {
            "perPage": 1, "skipTotal": 1, "filter": 'url = "https://example.test/a\\"b"',
        })

    async def test_repeated_or_malformed_pages_do_not_return_partial_history(self):
        first = {"page": 1, "totalPages": 2, "items": [{"id": "one"}]}
        for second in (first, {"page": 2, "totalPages": 2}, {"page": 2, "items": [None], "totalPages": 2}):
            with patch.object(self.client, "request", side_effect=[first, second]), self.assertRaises(PocketBaseError):
                await self.client.list_records("videos")

    async def test_close_rejects_new_requests_and_drains_accepted_writes(self):
        entered, release = threading.Event(), threading.Event()

        def send(*args):
            entered.set()
            release.wait(3)
            return {"id": "saved"}

        with patch.object(self.client, "_request_sync", side_effect=send) as worker:
            write = asyncio.create_task(self.client.create_record("videos", {}))
            self.assertTrue(await asyncio.to_thread(entered.wait, 2))
            close = asyncio.create_task(self.client.close())
            try:
                await asyncio.sleep(0)
                self.assertFalse(close.done())
                with self.assertRaises(PocketBaseError):
                    await self.client.create_record("videos", {})
            finally:
                release.set()
            self.assertEqual(await write, {"id": "saved"})
            await close
            worker.assert_called_once()

    async def test_pocketbase_ignores_environment_proxy_and_rejects_redirects(self):

        received = []

        async def handler(reader, writer):
            request = await reader.readuntil(b"\r\n\r\n")
            received.append(request.split(b"\r\n", 1)[0])
            writer.write(b"HTTP/1.1 302 Found\r\nLocation: " + proxy.encode() + b"/other\r\n"
                         b"Content-Length: 0\r\nConnection: close\r\n\r\n")
            await writer.drain()
            writer.close()
            await writer.wait_closed()

        origin = await asyncio.start_server(handler, "127.0.0.1", 0)
        trap = await asyncio.start_server(handler, "127.0.0.1", 0)
        async with origin, trap:
            proxy = f"http://127.0.0.1:{trap.sockets[0].getsockname()[1]}"
            client = PocketBaseClient(f"http://127.0.0.1:{origin.sockets[0].getsockname()[1]}")
            client.token = "synthetic"
            with patch.dict("os.environ", {"http_proxy": proxy}, clear=True), self.assertRaises(PocketBaseError):
                await client.request("GET", "/api/health")
            self.assertEqual(received, [b"GET /api/health HTTP/1.1"])
