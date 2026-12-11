import json
import os
import tempfile
import unittest
from contextlib import contextmanager
from http.cookiejar import CookieJar
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from cryptography.exceptions import InvalidTag
from curl_cffi.requests import Cookies

from src.backend.account_session_vault import restore, snapshot
from src.shared.session_vault import Passphrase, SessionVault
from src.shared.session_vault.hardware import FidoKey


class VaultTests(unittest.TestCase):
    def test_restart_authentication_tamper_and_create_only(self):
        phrase = "violet maple sample fixture"
        payload = [["fixture", "private-test-value"]]
        with tempfile.TemporaryDirectory() as work:
            vault = SessionVault(Path(work), {"passphrase": Passphrase()})
            record = vault.prepare("pornhub", "passphrase", phrase, payload)
            self.assertNotIn(b"private-test-value", record)
            self.assertNotIn(phrase.encode(), record)
            vault.publish("pornhub", record)
            cold = SessionVault(Path(work), vault.methods)
            self.assertEqual(cold.open("pornhub", phrase), payload)
            with self.assertRaises(InvalidTag):
                cold.open("pornhub", "a different long passphrase")
            with self.assertRaises(FileExistsError):
                cold.publish("pornhub", b"replacement")
            path = cold.path("pornhub")
            self.assertEqual(path.read_bytes(), record)
            if os.name == "posix":
                self.assertEqual(path.stat().st_mode & 0o077, 0)
            changed = json.loads(record)
            changed["header"]["provider"] = "xvideos"
            cold.publish("xvideos", json.dumps(changed).encode())
            with self.assertRaises(InvalidTag):
                cold.open("xvideos", phrase)
            cold.forget("pornhub")
            self.assertFalse(path.exists())
            self.assertTrue(cold.path("xvideos").exists())

    def test_pin_needs_native_store_secret_and_correct_pin(self):
        from src.shared.session_vault.desktop_pin import DesktopPin

        values = {}
        store = MagicMock()
        store.set_password.side_effect = lambda service, name, data: values.update({(service, name): data})
        store.get_password.side_effect = lambda service, name: values.get((service, name))
        store.delete_password.side_effect = lambda service, name: values.pop((service, name))
        with tempfile.TemporaryDirectory() as work:
            vault = SessionVault(Path(work), {"pin": DesktopPin(store)})
            pin = "48213947"
            record = vault.prepare("xhamster", "pin", pin, ["fixture"])
            self.assertNotIn(next(iter(values.values())).encode(), record)
            self.assertNotIn(pin.encode(), record)
            vault.publish("xhamster", record)
            self.assertEqual(vault.open("xhamster", pin), ["fixture"])
            with self.assertRaises(InvalidTag):
                vault.open("xhamster", "48213948")
            with self.assertRaises(ValueError):
                vault.prepare("pornhub", "pin", "123", [])
            vault.forget("xhamster")
            self.assertEqual(values, {})
            vault.publish("xhamster", record)
            with self.assertRaises(ValueError):
                vault.open("xhamster", pin)

    def test_short_pin_never_becomes_a_software_unlock_method(self):
        for secret in ("12345678", "1" * 24, "password"):
            with self.assertRaises(ValueError):
                Passphrase().enroll("pornhub", secret)

    def test_fido_requires_verified_presence_and_prf_secret(self):
        key = os.urandom(32)
        auth = SimpleNamespace(is_user_verified=lambda: True, is_user_present=lambda: True)
        result = SimpleNamespace(response=SimpleNamespace(authenticator_data=auth),
                                 client_extension_results=SimpleNamespace(prf=SimpleNamespace(
                                     results=SimpleNamespace(first=key))))
        client = MagicMock()
        client.make_credential.return_value.raw_id = b"fixture-id"
        client.get_assertion.return_value.get_response.return_value = result

        @contextmanager
        def interactive(_):
            yield client

        with patch.object(FidoKey, "client", staticmethod(interactive)):
            device = FidoKey()
            stored, params = device.enroll("pornhub", "")
            self.assertEqual(stored, device.unlock("pornhub", "", params))
            request = client.get_assertion.call_args.args[0]
            self.assertEqual(request["userVerification"], "required")
            self.assertEqual(request["allowCredentials"][0]["id"], b"fixture-id")
            self.assertNotIn(key.hex(), str(params))
            auth.is_user_present = lambda: False
            with self.assertRaises(ValueError):
                device.unlock("pornhub", "", params)


class SessionSnapshotTests(unittest.IsolatedAsyncioTestCase):
    async def test_only_provider_cookies_restored_and_verified_in_fresh_client(self):
        cookies = Cookies(CookieJar())
        cookies.set("session", "sample", domain="www.pornhub.com", path="/private")
        cookies.set("foreign", "unrelated", domain="evilpornhub.com")
        client = SimpleNamespace(credentials={"password": "do-not-store"},
                                 core=SimpleNamespace(session=SimpleNamespace(cookies=cookies)),
                                 account=SimpleNamespace(), get_user=AsyncMock(), logged=False)
        rows = snapshot(client, "pornhub")
        self.assertEqual([row[0] for row in rows], ["session"])
        self.assertNotIn("do-not-store", repr(rows))
        cookies.clear()
        with patch("src.backend.account_session_vault.verify_account_session", AsyncMock(return_value="fixture")) as verify:
            self.assertEqual(await restore(client, "pornhub", rows), "fixture")
            verify.assert_awaited_once_with(client, "pornhub")
        restored, = list(cookies.jar)
        self.assertEqual((restored.domain, restored.path, restored.secure), ("www.pornhub.com", "/private", True))
        with self.assertRaises(ValueError):
            await restore(client, "xvideos", rows)
