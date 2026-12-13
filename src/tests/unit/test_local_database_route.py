"""Loopback database requests must stay on the device."""
import asyncio
import unittest
from unittest.mock import patch


class LocalDatabaseTests(unittest.IsolatedAsyncioTestCase):
    async def test_pocketbase_ignores_environment_proxy_and_rejects_redirects(self):
        from src.database.client import PocketBaseClient
        from src.database.errors import PocketBaseError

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
