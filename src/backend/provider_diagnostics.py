"""Opt-in live checks of provider preparation and the GUI download model."""
from __future__ import annotations

import asyncio
import json
from dataclasses import asdict, dataclass
from pathlib import Path
from time import monotonic
from typing import Literal
from unittest.mock import patch

from PySide6.QtTest import QAbstractItemModelTester, QSignalSpy

from src.backend.diagnostic_rows import check_insertions, check_video_row
from src.backend.notifications import public_message
from src.backend.profile_diagnostics import (
    PreparationErrors,
    ProfileFeedUnavailable,
    load_profile_cases,
    metadata_only_check,
    test_profile_url,
)
from src.shared.library_export import _atomic_write
from src.shared.media import VideoFilters
from src.shared.provider_test_cases import GUI_VIDEO_OVERRIDES, SINGLE_VIDEO_TESTS


@dataclass(frozen=True, slots=True)
class Case:
    name: str
    provider: str
    url: str
    profile: dict | None = None


@dataclass(frozen=True, slots=True)
class Result:
    name: str
    provider: str
    status: Literal["PASS", "FAIL", "SKIP"]
    elapsed_seconds: float
    detail: str


def select_cases(*, provider: str | None = None, profiles_only: bool = False,
                 videos_only: bool = False, include_profile_variants: bool = False) -> list[Case]:
    selected = provider.strip().casefold().removesuffix(".com") if provider is not None else None
    cases = []
    if not profiles_only:
        for name, url in SINGLE_VIDEO_TESTS:
            key = name.casefold().removesuffix(".com")
            cases.append(Case(name, key, GUI_VIDEO_OVERRIDES.get(key, url)))
    if not videos_only:
        for profile in load_profile_cases(include_variants=include_profile_variants):
            cases.append(Case(profile["id"], profile["provider"], profile["url"], profile))
    return [case for case in cases if selected is None or case.provider == selected]


async def test_url(backend, model, case: Case, *, timeout: float = 60) -> str:
    before = model.rowCount()
    inserted = QSignalSpy(model.rowsInserted)
    errors = PreparationErrors(backend)
    # Skip speculative transfer warm-up so no background request outlives the guard.
    with (metadata_only_check(items=1) as (_, directory),
          patch.object(backend._preparation, "request", return_value=None)):
        await asyncio.wait_for(
            backend._process_single_url(url=case.url, custom_options="", filters=VideoFilters()), timeout,
        )
        if message := errors.latest():
            raise AssertionError(f"GUI preparation failed: {message}")
        check_insertions(inserted, before, model.rowCount() - before, 1)
        _, detail = check_video_row(backend, model, before, directory)
        return detail


async def _run_case(backend, model, case: Case, timeout: float | None) -> Result:
    started = monotonic()
    existing = set(model.job_ids())
    limit = timeout if timeout is not None else (90 if case.profile is not None else 60)
    status: Literal["PASS", "FAIL", "SKIP"] = "PASS"
    try:
        if case.profile is None:
            detail = await test_url(backend, model, case, timeout=limit)
        else:
            profile = await test_profile_url(backend, model, case.profile, timeout=limit)
            detail = f"{profile['rows']} rows, {profile['streams']}"
    except ProfileFeedUnavailable as error:
        status, detail = "SKIP", public_message(error)
    except TimeoutError:
        status, detail = "FAIL", f"Timed out after {limit:g}s"
    except Exception as error:
        status, detail = "FAIL", f"{type(error).__name__}: {public_message(error)}"
    finally:
        for job in model.job_ids():
            if job not in existing:
                backend.remove_video(job)
    return Result(case.name, case.provider, status, round(monotonic() - started, 3), detail)


async def run_smoke_tests(backend, model, *, profiles_only: bool = False, videos_only: bool = False,
                          include_profile_variants: bool = False, provider: str | None = None,
                          timeout: float | None = None, report: Path | None = None) -> int:
    cases = select_cases(provider=provider, profiles_only=profiles_only, videos_only=videos_only,
                         include_profile_variants=include_profile_variants)
    if not cases:
        print("No live provider checks match this selection.")
        return 2

    tester = QAbstractItemModelTester(model, QAbstractItemModelTester.FailureReportingMode.Warning)
    results = []
    counts = {"PASS": 0, "FAIL": 0, "SKIP": 0}
    print("LIVE PROVIDER CHECKS", flush=True)
    for number, case in enumerate(cases, 1):
        result = await _run_case(backend, model, case, timeout)
        counts[result.status] += 1
        print(f"[{number:02d}/{len(cases):02d}] {result.name} {result.status} "
              f"({result.elapsed_seconds:.3f}s) {result.detail}", flush=True)
        if report is not None:
            results.append(asdict(result))
            data = {"passed": counts["PASS"], "failed": counts["FAIL"], "skipped": counts["SKIP"],
                    "total": number, "planned": len(cases), "complete": number == len(cases), "results": results}
            try:
                _atomic_write(report, (json.dumps(data, indent=2) + "\n").encode())
            except OSError as error:
                print(f"Could not write JSON report: {public_message(error)}")
                return 1
    del tester

    print(f"{counts['PASS']} passed | {counts['FAIL']} failed | {counts['SKIP']} restricted | {len(cases)} total")
    return int(counts["FAIL"] != 0)
