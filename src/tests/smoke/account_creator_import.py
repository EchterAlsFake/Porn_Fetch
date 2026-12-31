"""Live import and repeat import using one signed-in Brave account and a disposable library.

Run with python -m src.tests.smoke.account_creator_import redtube --pocketbase /path/to/pocketbase
"""
import argparse
import asyncio
import logging
import os
import tempfile
from pathlib import Path
from unittest.mock import patch


async def run(provider, binary, directory):
    from PySide6.QtCore import QSettings

    from src.backend import application, clients, config, creator_bridge
    from src.database.creators import SUBSCRIPTIONS
    from src.database.tracker import PocketBaseTracker
    from src.shared import browser_cookies
    from src.tests.support.backend import make_account_backend

    settings = config.SettingsManager(QSettings(str(directory / "settings.ini"), QSettings.IniFormat))
    settings.output_path = str(directory)
    with (patch.object(application, "app_settings", settings), patch.object(config, "app_settings", settings),
          patch.object(creator_bridge, "app_settings", settings), patch.object(browser_cookies, "BROWSERS", ("brave",))):
        backend = make_account_backend(directory)
        tracker = PocketBaseTracker(directory / "db", enabled=False, binary_path=binary)
        bridge = creator_bridge.CreatorBridge(backend, tracker)
        try:
            backend.login_account(provider, "", "", True)
            await backend._login_task
            assert backend.accountStates[provider]["phase"] == "connected", "Requires a signed-in Brave account"
            await bridge.ensure_ready()

            async def import_once():
                bridge.importSubscriptions(provider)
                task = bridge._import_task
                bridge.importSubscriptions(provider)
                assert task is not None and task is bridge._import_task
                await task
                state = bridge.subscriptionImport
                assert state["phase"] == "done" and state["failed"] == 0, "Subscription import did not complete"
                return state

            first = await import_once()
            rows = [row async for row in bridge.repo.all(SUBSCRIPTIONS)]
            assert first["added"] == len(rows)
            assert all(row["startup"] and not row["automatic"] for row in rows)
            await asyncio.gather(*bridge.library.scan_tasks.values())
            if rows:
                await bridge.repo.put(SUBSCRIPTIONS, rows[0]["id"], {"startup": False})
            again = await import_once()
            assert again["added"] == 0 and again["existing"] == first["added"] + first["existing"]
            if rows:
                assert not (await bridge.repo.get(SUBSCRIPTIONS, rows[0]["id"]))["startup"]
        finally:
            await bridge.close()
            await tracker.close()
            await clients.close_all_clients()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("provider", choices=("redtube", "pornhub", "youporn", "redgifs", "eporner", "beeg", "porntrex", "empflix", "tnaflix", "tube8"))
    parser.add_argument("--pocketbase", type=Path, required=True)
    args = parser.parse_args()
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    os.environ["PORN_FETCH_TEST_ENV"] = "1"
    logging.disable(logging.CRITICAL)
    from PySide6.QtGui import QGuiApplication
    app = QGuiApplication([])
    with tempfile.TemporaryDirectory() as temporary:
        asyncio.run(run(args.provider, args.pocketbase, Path(temporary)))
    print("Live subscription import and repeat import passed.")
