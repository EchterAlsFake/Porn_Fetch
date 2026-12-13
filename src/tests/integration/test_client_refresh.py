from __future__ import annotations

import unittest
from unittest.mock import PropertyMock, patch

from src.backend import clients
from src.backend.config import app_settings


class ClientRefreshTests(unittest.IsolatedAsyncioTestCase):
    async def test_explicit_proxy_replaces_live_sessions(self) -> None:
        original_session = clients.core.session
        proxy = "https://127.0.0.1:49099"

        try:
            with patch.object(type(app_settings), "proxy", new_callable=PropertyMock, return_value=proxy):
                clients.refresh_clients()
                self.assertIsNot(clients.core.session, original_session)
                self.assertEqual(clients.config.proxy, proxy)
                self.assertEqual(clients.config.http_version, "v2")
                self.assertIsNone(clients.config.dns_over_https)
                self.assertEqual(clients.core.session.proxies, {"all": proxy})
        finally:
            clients.refresh_clients()
            await clients.close_retired_sessions()


    async def test_only_same_route_refresh_copies_identity_and_manual_reset_rotates_it(self):
        from src.shared.errors import SNILeak
        try:
            with patch.object(type(app_settings), "proxy", new_callable=PropertyMock, return_value="") as proxy:
                clients.refresh_clients(new_identity=True)
                for core in (clients.core, clients.core_xv):
                    core.session.cookies.set("site_token", "private")
                    core.session.headers["Authorization"] = "private"
                clients.refresh_clients()
                for core in (clients.core, clients.core_xv):
                    self.assertEqual(core.session.cookies.get("site_token"), "private")
                    self.assertEqual(core.session.headers["Authorization"], "private")
                for target in ("https://127.0.0.1:49100", "", ""):
                    stale = clients.core.session
                    stale.cookies.set("site_token", "private")
                    stale.headers["Authorization"] = "private"
                    isolation = clients.core._isolation
                    manual = proxy.return_value == target
                    proxy.return_value = target
                    self.assertTrue(clients.refresh_clients(new_identity=manual))
                    for core in (clients.core, clients.core_xv):
                        self.assertIsNone(core.session.cookies.get("site_token"))
                        self.assertNotIn("Authorization", core.session.headers)
                    self.assertNotEqual(isolation, clients.core._isolation)
                    with self.assertRaises(SNILeak):
                        await stale.get("https://127.0.0.1:9/stale")
        finally:
            clients.refresh_clients(new_identity=True)
            await clients.close_retired_sessions()


if __name__ == "__main__":
    unittest.main()
