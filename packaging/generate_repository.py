"""Build-time automation tool to stage packages, run repogen, and build Qt IFW installers."""
from __future__ import annotations

import argparse
import json
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from scripts import build_output  # noqa: E402
from src.shared.pocketbase_release import platform_asset  # noqa: E402
from src.shared.version import BUILD_CHANNEL, RELEASE_TIMESTAMP, __version__  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
logger = logging.getLogger("qt_ifw_builder")


def run_archive_tool(command: list[str], output: Path, compression: int, benchmark: bool) -> None:
    """Compare IFW compression using identical staged inputs; retain the smallest result."""
    if not benchmark:
        build_output.run([*command[:-1], "--compression", str(compression), command[-1]], label=f"Package {output.name}")
        return
    if output.exists():
        raise FileExistsError(f"Benchmark output already exists: {output}")
    with tempfile.TemporaryDirectory(prefix="ifw-compression-", dir=output.parent) as temporary:
        results = []
        for level in (5, 7, 9):
            candidate = Path(temporary) / str(level) / output.name
            candidate.parent.mkdir()
            started = time.monotonic()
            build_output.run([*command[:-1], "--compression", str(level), str(candidate)],
                             label=f"Benchmark {output.name} (compression {level})")
            size = (candidate.stat().st_size if candidate.is_file() else
                    sum(path.stat().st_size for path in candidate.rglob("*")
                        if path.is_file() and not path.is_symlink()))
            results.append({"level": level, "bytes": size, "seconds": time.monotonic() - started})
        winner = min(results, key=lambda result: (result["bytes"], result["level"]))
        shutil.move(str(Path(temporary) / str(winner["level"]) / output.name), output)
        output.with_name(output.name + ".compression.json").write_text(
            json.dumps({"selected_level": winner["level"], "results": results}, indent=2) + "\n",
            encoding="utf-8",
        )


def prepare_staging_directory(
    staging_dir: Path,
    dist_dir: Path,
    pocketbase_binary: Path | None,
    target_platform: str,
    target_arch: str,
    version: str,
    ffmpeg_binary: Path | None = None,
    maintenance_tool: Path | None = None,
    macos_signed: bool = False,
) -> tuple[Path, Path]:
    """Prepare config/ and packages/ directories for binarycreator and repogen."""
    template_config = PROJECT_ROOT / "packaging" / "installer" / "config" / "config.xml.template"
    package_templates = PROJECT_ROOT / "packaging" / "installer" / "packages"

    config_dir = staging_dir / "config"
    packages_dir = staging_dir / "packages"
    pkg_comp = packages_dir / "to.pornfetch.echteralsfake"
    data_dest = pkg_comp / "data"

    # Staging may be reused; old payload files must not leak into another component.
    if packages_dir.exists():
        shutil.rmtree(packages_dir)
    config_dir.mkdir(parents=True, exist_ok=True)
    data_dest.mkdir(parents=True, exist_ok=True)
    for asset in template_config.parent.glob("*.qss"):
        shutil.copy2(asset, config_dir)

    graphics_dir = PROJECT_ROOT / "src" / "frontend" / "graphics"
    for suffix in ("png", "ico", "icns"):
        shutil.copy2(graphics_dir / f"logo_transparent.{suffix}", config_dir)

    # 1. Render config.xml
    repo_tag = f"{target_platform}_{target_arch}"
    config_xml_text = template_config.read_text(encoding="utf-8")
    # Leave room for both translated disk space labels beside the Windows sidebar.
    config_xml_text = config_xml_text.replace("@WIZARD_WIDTH@", "1024" if target_platform == "windows" else "800")
    config_xml_text = config_xml_text.replace("@TARGET_REPO@", BUILD_CHANNEL + "/" + repo_tag)
    config_xml_text = config_xml_text.replace("<Version>3.9.0</Version>", f"<Version>{version}</Version>")
    if target_platform == "windows":
        # The default @HomeDir@ can itself contain non-ASCII characters.
        config_xml_text = config_xml_text.replace(
            "</Installer>", "    <AllowNonAsciiCharacters>true</AllowNonAsciiCharacters>\n</Installer>"
        )
    if target_platform == "darwin":
        # binarycreator copies existing file paths into its resources, rewriting
        # /usr/bin/open as _usr_bin_open. Resolve the root slash at install time.
        config_xml_text = config_xml_text.replace(
            "</Installer>",
            "    <RunProgram>@RootDir@usr/bin/open</RunProgram>\n"
            "    <RunProgramArguments>\n"
            "        <Argument>@TargetDir@/Porn Fetch.app</Argument>\n"
            "    </RunProgramArguments>\n"
            "    <RunProgramDescription>Open %1</RunProgramDescription>\n"
            "</Installer>",
        )
    if macos_signed:
        config_xml_text = config_xml_text.replace("</Installer>", "    <MaintenanceToolName>maintenancetool</MaintenanceToolName>\n</Installer>")
    config_dest = config_dir / "config.xml"
    config_dest.write_text(config_xml_text, encoding="utf-8")

    # 2. Copy meta files (package.xml, installscript.qs)
    templates = list(package_templates.iterdir())
    if maintenance_tool is not None:
        if target_platform != "windows" or not maintenance_tool.is_file():
            raise ValueError("--maintenance-tool requires an existing Windows installerbase.exe")
        templates.append(PROJECT_ROOT / "packaging/installer/maintenance")
    elif macos_signed:
        if target_platform != "darwin":
            raise ValueError("Signed macOS maintenance tools require a Darwin target")
        templates.append(PROJECT_ROOT / "packaging/installer/maintenance")
    for template in templates:
        component_name = "to.pornfetch.echteralsfake.maintenance" if template.name == "maintenance" else template.name
        meta_dest = packages_dir / component_name / "meta"
        meta_dest.mkdir(parents=True, exist_ok=True)
        for f in (template / "meta").iterdir():
            source = (template / "installscript-macos.qs"
                      if macos_signed and template.name == "maintenance" and f.name == "installscript.qs" else f)
            content = source.read_text(encoding="utf-8")
            if f.name == "package.xml":
                content = content.replace("<Version>3.9.0</Version>", f"<Version>{version}</Version>")
                if (maintenance_tool is not None or macos_signed) and template.name == "to.pornfetch.echteralsfake":
                    content = content.replace("</Package>",
                                              "    <Dependencies>to.pornfetch.echteralsfake.maintenance</Dependencies>\n</Package>")
                release_date = datetime.fromtimestamp(RELEASE_TIMESTAMP, timezone.utc).strftime("%Y-%m-%d")
                content = re.sub(r"<ReleaseDate>.*?</ReleaseDate>", f"<ReleaseDate>{release_date}</ReleaseDate>", content)
            (meta_dest / f.name).write_text(content, encoding="utf-8")

    if maintenance_tool is not None:
        maintenance_data = packages_dir / "to.pornfetch.echteralsfake.maintenance/data"
        maintenance_data.mkdir(parents=True)
        shutil.copy2(maintenance_tool, maintenance_data / "installerbase.exe")

    # 3. Copy application distribution files into data/
    logger.info("Copying standalone distribution files from %s to %s...", dist_dir, data_dest)
    for item in dist_dir.iterdir():
        dest = data_dest / item.name
        if item.is_dir():
            shutil.copytree(item, dest, dirs_exist_ok=True, symlinks=target_platform == "darwin")
        else:
            shutil.copy2(item, dest)

    # Ensure executable name matches expected "Porn Fetch" / "Porn Fetch.exe"
    if target_platform == "windows":
        for name in ("deploy_main.exe", "main.exe"):
            if (data_dest / name).is_file() and not (data_dest / "Porn Fetch.exe").is_file():
                shutil.copy2(data_dest / name, data_dest / "Porn Fetch.exe")
    elif target_platform == "linux":
        if (data_dest / "main.bin").is_file() and not (data_dest / "Porn Fetch").is_file():
            shutil.copy2(data_dest / "main.bin", data_dest / "Porn Fetch")
            (data_dest / "Porn Fetch").chmod(0o755)

    # 4. Resolve the tools before removing bundled copies from the core payload.
    # Optional tools live outside the macOS app so adding/removing them does not
    # invalidate the application's code signature.
    pb_bin = pocketbase_binary
    if not pb_bin or not pb_bin.is_file():
        os_label, _, binary_name = platform_asset(target_platform, target_arch)
        candidates = [
            PROJECT_ROOT / "third_party" / binary_name,
            PROJECT_ROOT / "packaging" / "pocketbase" / os_label / binary_name,
            PROJECT_ROOT / binary_name,
        ]
        for candidate in candidates:
            if candidate.is_file():
                pb_bin = candidate
                break

    if not pb_bin or not pb_bin.is_file():
        raise FileNotFoundError(
            f"PocketBase binary was not found for {target_platform}_{target_arch}. "
            "Pass --pocketbase-binary or fetch it before packaging."
        )

    ff_bin = ffmpeg_binary
    ff_name = "ffmpeg.exe" if target_platform == "windows" else "ffmpeg"
    if not ff_bin or not ff_bin.is_file():
        ff_candidates = [
            PROJECT_ROOT / "third_party" / ff_name,
            PROJECT_ROOT / "packaging" / "ffmpeg" / target_platform / target_arch / ff_name,
            PROJECT_ROOT / ff_name,
        ]
        for cand in ff_candidates:
            if cand.is_file():
                ff_bin = cand
                break

    if not ff_bin or not ff_bin.is_file():
        raise FileNotFoundError(
            f"FFmpeg binary was not found for {target_platform}_{target_arch}. "
            "Pass --ffmpeg-binary or fetch it before packaging."
        )

    pb_name = "pocketbase.exe" if target_platform == "windows" else "pocketbase"
    for tool, source, name in (("pocketbase", pb_bin, pb_name), ("ffmpeg", ff_bin, ff_name)):
        destination = packages_dir / f"to.pornfetch.echteralsfake.{tool}" / "data" / "third_party" / name
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, destination)
        if target_platform != "windows":
            destination.chmod(0o755)

    tool_names = {"pocketbase", "pocketbase.exe", "ffmpeg", "ffmpeg.exe"}
    for path in data_dest.rglob("*"):
        if (path.is_file() or path.is_symlink()) and (
            path.name in tool_names or path.name.removesuffix(".sha256") in tool_names
        ):
            path.unlink()

    return config_dest, packages_dir


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Stage files and run repogen / binarycreator for Qt Installer Framework.",
    )
    parser.add_argument(
        "--dist-dir",
        required=True,
        type=Path,
        help="Path to compiled Nuitka standalone output directory",
    )
    parser.add_argument(
        "--platform",
        default=platform.system().lower(),
        choices=["windows", "linux", "macos", "darwin", "win32"],
        help="Target OS platform (default: current OS)",
    )
    parser.add_argument(
        "--arch",
        default=platform.machine().lower(),
        help="Target CPU architecture: x64/amd64, arm64/aarch64 (default: current arch)",
    )
    parser.add_argument(
        "--pocketbase-binary",
        type=Path,
        default=None,
        help="Explicit path to PocketBase executable",
    )
    parser.add_argument(
        "--ffmpeg-binary",
        type=Path,
        default=None,
        help="Explicit path to FFmpeg executable",
    )
    parser.add_argument(
        "--maintenance-tool",
        type=Path,
        help="Signed Windows installerbase.exe to ship as the mandatory maintenance component",
    )
    parser.add_argument(
        "--output-repo",
        type=Path,
        default=None,
        help="Destination directory for repogen online repository",
    )
    parser.add_argument(
        "--output-installer",
        type=Path,
        default=None,
        help="Destination path for binarycreator installer binary (e.g. PornFetch-Setup.exe)",
    )
    parser.add_argument(
        "--staging-dir",
        type=Path,
        default=PROJECT_ROOT / "build_installer_tmp",
        help="Temporary directory for staging config and packages",
    )
    parser.add_argument(
        "--version",
        default=__version__,
        help=f"Application version (default: {__version__})",
    )

    parser.add_argument("--compression", type=int, choices=(0, 1, 3, 5, 7, 9), default=5)
    parser.add_argument("--benchmark-compression", action="store_true",
                        help="Compare IFW levels 5/7/9 and retain the smallest output (slower)")

    build_output.add_arguments(parser)
    args = parser.parse_args(argv)
    build_output.configure(args)
    logger.setLevel(logging.INFO)

    raw_os = "windows" if args.platform in {"win32", "windows"} else "darwin" if args.platform in {"darwin", "macos"} else "linux"
    raw_arch = "amd64" if args.arch in {"x86_64", "amd64", "x64"} else "arm64" if args.arch in {"aarch64", "arm64"} else args.arch

    if not args.dist_dir.is_dir():
        logger.error("Distribution directory does not exist: %s", args.dist_dir)
        return 1

    staging_dir = args.staging_dir.resolve()
    staging_dir.mkdir(parents=True, exist_ok=True)
    macos_signed = raw_os == "darwin" and os.environ.get("PORN_FETCH_MACOS_SIGNING") == "1"

    config_xml, packages_dir = prepare_staging_directory(
        staging_dir=staging_dir,
        dist_dir=args.dist_dir.resolve(),
        pocketbase_binary=args.pocketbase_binary.resolve() if args.pocketbase_binary else None,
        target_platform=raw_os,
        target_arch=raw_arch,
        version=args.version,
        ffmpeg_binary=args.ffmpeg_binary.resolve() if args.ffmpeg_binary else None,
        maintenance_tool=args.maintenance_tool.resolve() if args.maintenance_tool else None,
        macos_signed=macos_signed,
    )

    if raw_os == "darwin":
        # Removing the previously bundled tools changes the signed app resources.
        app = packages_dir / "to.pornfetch.echteralsfake" / "data" / "Porn Fetch.app"
        if macos_signed:
            signer = PROJECT_ROOT / "packaging/sign_macos.py"
            subprocess.run([sys.executable, str(signer), "sign", str(app), "--runtime", "python"], check=True)
            subprocess.run([sys.executable, str(signer), "notarize", str(app)], check=True)
            # IFW 4.11 can install a pre-signed app bundle without mutating it.
            maintenance_data = packages_dir / "to.pornfetch.echteralsfake.maintenance/data"
            maintenance_data.mkdir(parents=True)
            creator = Path(shutil.which("binarycreator") or "binarycreator").resolve()
            subprocess.run([str(creator), "-c", str(config_xml), "--mt"], cwd=maintenance_data, check=True)
            maintenance = maintenance_data / "maintenancetool.app"
            updater = maintenance_data / "maintenanceToolUpdater"
            shutil.copy2(creator.parent / "maintenanceToolUpdater", updater)
            subprocess.run([sys.executable, str(signer), "sign", str(maintenance), "--runtime", "qt"], check=True)
            subprocess.run([sys.executable, str(signer), "sign", str(updater)], check=True)
            subprocess.run([sys.executable, str(signer), "notarize-files", str(maintenance), str(updater)], check=True)
        else:
            subprocess.run(["codesign", "--force", "--deep", "--sign", "-", str(app)], check=True)
            subprocess.run(["codesign", "--verify", "--deep", "--strict", str(app)], check=True)

    # 1. Run repogen if --output-repo is specified
    if args.output_repo:
        repogen = shutil.which("repogen") or "repogen"
        repo_out = args.output_repo.resolve()
        repo_out.parent.mkdir(parents=True, exist_ok=True)
        cmd_repo = [repogen, "-p", str(packages_dir), str(repo_out)]
        logger.info("Generating online repository: %s", " ".join(cmd_repo))
        try:
            run_archive_tool(cmd_repo, repo_out, args.compression, args.benchmark_compression)
            logger.info("Online repository successfully created at: %s", repo_out)
        except Exception as exc:
            logger.error("Failed to run repogen: %s", exc)
            return 1

    # 2. Run binarycreator if --output-installer is specified
    if args.output_installer:
        binarycreator = shutil.which("binarycreator") or "binarycreator"
        inst_out = args.output_installer.resolve()
        inst_out.parent.mkdir(parents=True, exist_ok=True)
        cmd_inst = [binarycreator, "--hybrid", "-c", str(config_xml), "-p", str(packages_dir), str(inst_out)]
        logger.info("Generating hybrid installer: %s", " ".join(cmd_inst))
        try:
            run_archive_tool(cmd_inst, inst_out, args.compression, args.benchmark_compression)
            logger.info("Installer successfully created at: %s", inst_out)
        except Exception as exc:
            logger.error("Failed to run binarycreator: %s", exc)
            return 1

    return 0


if __name__ == "__main__":
    sys.exit(main())
