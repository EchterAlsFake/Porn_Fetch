"""Exercise the iOS vault ABI and GUI recovery paths with temporary sessions only."""
import ctypes
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PySide6.QtCore import Qt

from src.backend import account_controller
from src.shared.session_vault import SessionVault
from src.shared.session_vault.mobile import IOSVaultError, MobileKey, ios_key
from src.tests.support.backend import make_account_backend


class IOSVaultTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.native = Mock(return_value=1)
        # macOS also loads system libraries through ctypes when FIDO2 is imported.
        # Stub the iOS bridge's loader without replacing CDLL process-wide.
        bridge_ctypes = SimpleNamespace(**vars(ctypes))
        bridge_ctypes.CDLL = Mock(return_value=SimpleNamespace(pf_vault_key=self.native))
        self.enterContext(patch("src.shared.session_vault.mobile.ctypes", bridge_ctypes))

    def test_status_contract_and_buffer_cleanup(self):
        for result, issue in ((0, "unavailable"), (-1, "cancelled"), (-2, "locked"), (-3, "missing"),
                              (-4, "rejected"), (-5, "failure"), (2, "failure")):
            with self.subTest(result=result):
                self.native.return_value = result
                with self.assertRaises(IOSVaultError) as caught:
                    ios_key("enroll", "fixture", b"x" * 32)
                self.assertEqual(caught.exception.issue, "biometric_" + issue)
                self.assertEqual(self.native.call_args.args[2].raw, bytes(32))

    def test_forget_while_biometrics_unavailable_still_deletes_the_key(self):
        with patch("sys.platform", "ios"):
            vault = SessionVault(self.directory)
            vault.publish("pornhub", vault.prepare("pornhub", "biometric", "", ["test"]))
            name = self.native.call_args.args[1]
            self.native.return_value = -2
            cold = SessionVault(self.directory)
            self.assertNotIn("biometric", cold.methods)
            self.native.return_value = 1
            cold.forget("pornhub")
            self.assertEqual(self.native.call_args.args[:2], (3, name))
            self.assertFalse(cold.path("pornhub").exists())

    def test_corrupt_reference_can_be_removed_without_guessing_a_key(self):
        with patch("sys.platform", "ios"):
            vault = SessionVault(self.directory, {})
            header = {"provider": "pornhub", "method": "biometric", "version": 1, "parameters": {"id": "bad"}}
            vault.publish("pornhub", json.dumps({"header": header}).encode())
            vault.forget("pornhub")
            self.native.assert_not_called()
            self.assertFalse(vault.path("pornhub").exists())

    def test_unlock_rechecks_availability_and_uses_the_original_identity(self):
        stored = {}

        def bridge(op, name, buffer):
            if op == 1:
                stored[name] = buffer.raw
            if op == 2:
                ctypes.memmove(buffer, stored[name], 32)
            return 1

        with patch("sys.platform", "ios"):
            self.native.side_effect = bridge
            vault = SessionVault(self.directory)
            vault.publish("pornhub", vault.prepare("pornhub", "biometric", "", ["test"]))
            with patch.object(MobileKey, "available", return_value=False):
                cold = SessionVault(self.directory)
            self.assertEqual(cold.open("pornhub", ""), ["test"])
            self.assertEqual(self.native.call_args.args[2].raw, bytes(32))

    async def test_disconnect_retries_the_same_key_after_deletion_fails(self):
        backend = make_account_backend(self.directory)
        with patch("sys.platform", "ios"), patch.object(backend, "_drop_account_client") as drop:
            vault = backend._vault = SessionVault(self.directory)
            vault.publish("pornhub", vault.prepare("pornhub", "biometric", "", ["test"]))
            name = self.native.call_args.args[1]
            backend._saved_methods["pornhub"] = "biometric"
            self.native.return_value = -5
            backend.disconnect_account("pornhub")
            backend.disconnect_account("pornhub")
            backend.cancel_account_operation("pornhub")
            backend.lock_account_session("pornhub")
            drop.assert_called_once_with("pornhub")
            self.assertEqual(backend._connection("pornhub")["phase"], "removing")
            await backend._account_tasks["pornhub"][0]
            self.assertEqual(backend._connection("pornhub")["error"], "vault_remove")
            self.assertEqual(backend._connection("pornhub")["phase"], "locked")
            self.assertTrue(vault.path("pornhub").exists())
            self.native.return_value = 1
            backend.disconnect_account("pornhub")
            await backend._account_tasks["pornhub"][0]
            self.assertEqual([call.args[:2] for call in self.native.call_args_list[-2:]], [(3, name), (3, name)])
            self.assertFalse(vault.path("pornhub").exists())
            self.assertFalse(backend._saved_methods.get("pornhub"))

    def test_foreground_refresh_emits_only_for_changed_availability(self):
        backend = make_account_backend(self.directory)
        backend._vault = SessionVault(self.directory, {})
        changes = []
        backend.vaultMethodsChanged.connect(lambda: changes.append(backend.vaultMethods))
        with (patch("src.backend.application.is_ios", True),
              patch.object(MobileKey, "available", side_effect=[True, True, False])):
            for _ in range(3):
                backend.lock_saved_accounts_on_suspend(Qt.ApplicationActive)
        self.assertEqual(changes, [["biometric"], []])

    async def test_prompt_outcomes_reach_the_locked_account(self):
        backend = make_account_backend(self.directory)
        backend._account_generation["pornhub"] = 1
        backend._saved_methods["pornhub"] = "biometric"
        for code, issue in ((-1, "biometric_cancelled"), (-2, "biometric_locked"), (-3, "biometric_missing")):
            with patch.object(backend._vault, "open", side_effect=IOSVaultError(code)):
                await account_controller.unlock_account_session(backend, "pornhub", "", 1)
            self.assertEqual(backend._connection("pornhub")["phase"], "locked")
            self.assertEqual(backend._connection("pornhub")["error"], issue)
