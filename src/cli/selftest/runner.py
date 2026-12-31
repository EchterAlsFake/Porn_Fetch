"""Console runner for the separated CLI diagnostic suites."""
from __future__ import annotations

import time
from functools import partial

from rich.console import Console
from rich.text import Text

from src.shared.file_io import run_worker

from ..concurrency import bounded_map, validate_concurrency
from ..providers import ClientPool, ProviderCleanupError
from ..settings import CliSettings, SettingsStore
from ..terminal import Table, print_screen, terminal_console
from .cases import COLLECTION_TESTS, GALLERY_TESTS, PROFILE_TESTS, SHORTS_TESTS, SINGLE_VIDEO_TESTS
from .downloads import test_active_download, test_active_gallery_download
from .models import TestResult
from .offline import run_offline_tests
from .online import test_gallery, test_stream, test_video


async def run_cli_self_test(
    filter_pattern: str | None = None,
    concurrency: int = 2,
    include_downloads: bool = False,
    pq_mode: str | None = None,
    *,
    suite: str = "all",
    settings: CliSettings | None = None,
    console: Console | None = None,
) -> int:
    validate_concurrency(concurrency)
    if suite not in {"offline", "online", "all"}:
        raise ValueError("Unknown diagnostics suite")
    console = console or terminal_console()
    print_screen(console, "Diagnostics")
    started = time.perf_counter()
    pattern = filter_pattern.casefold().strip() if filter_pattern else ""
    offline_only = suite == "offline" or pattern in {"offline", "unit", "core"}
    results = [] if suite == "online" else await run_offline_tests()

    if not offline_only:
        # Online tests must respect the selected connection. Keep their output,
        # tracking and library options isolated from normal downloads.
        active = settings if settings is not None else await run_worker(SettingsStore().load)
        settings = active.overridden(pq_mode=pq_mode)
        pool = ClientPool(settings.to_runtime_config())

        def selected(cases: list[tuple[str, str]]) -> list[tuple[str, str]]:
            if not pattern:
                return cases
            return [case for case in cases if pattern in " ".join(case).casefold()]

        try:
            operations = [partial(test_video, name, url, pool) for name, url in selected(SINGLE_VIDEO_TESTS + SHORTS_TESTS)]
            operations += [partial(test_gallery, name, url, pool) for name, url in selected(GALLERY_TESTS)]
            operations += [partial(test_stream, "Collection", name, url, pool) for name, url in selected(COLLECTION_TESTS)]
            operations += [partial(test_stream, "Profile", name, url, pool) for name, url in selected(PROFILE_TESTS)]
            with console.status("[cyan]Running provider diagnostics...[/]"):
                results.extend(await bounded_map(operations, lambda start: start(), concurrency))
            if include_downloads:
                results.append(await test_active_download(pool, CliSettings(pq_mode=settings.pq_mode)))
                for name, url in selected(GALLERY_TESTS):
                    results.append(await test_active_gallery_download(name, url, pool))
        finally:
            try:
                await pool.close()
            except ProviderCleanupError:
                results.append(TestResult("Provider", "Session cleanup", "", False,
                                          "Could not close all provider sessions.", 0))

    table = Table(title="Porn Fetch test results")
    table.add_column("Result")
    table.add_column("Category")
    table.add_column("Test")
    table.add_column("Details")
    for result in results:
        status = Text("PASS", style="green") if result.passed else Text("FAIL", style="red")
        table.add_row(status, result.category, result.name, result.details or str(result.error))
    console.print(table)

    failed = sum(not result.passed for result in results)
    console.print(Text(
        f"{len(results) - failed} passed, {failed} failed in {time.perf_counter() - started:.1f}s",
        style="green" if not failed else "yellow",
    ))
    return 1 if failed else 0
