"""Generate and run the manual workflow for an app repository."""

import hashlib
import json
import re
import shutil
import subprocess
import time
from pathlib import Path
from urllib.parse import quote

from . import verify

WORKFLOW = Path(".github/workflows/iphone.yml")
TEMPLATE = """name: iPhone
on:
  workflow_dispatch:
    inputs:
      simulator:
        description: Preview in Simulator instead of making an IPA
        type: boolean
        default: false
permissions:
  contents: read
jobs:
  build:
    uses: EchterAlsFake/PySide6-to-iOS/.github/workflows/ios.yml@master
    with:
      project: PROJECT_PATH
      simulator: ${{ inputs.simulator }}
"""


def repository(root):
    return next((p for p in (root, *root.parents) if (p / ".git").exists()), root)


def workflow(root):
    repo = repository(root)
    path = repo / WORKFLOW
    if path.resolve() != path:
        raise ValueError(f"Keep {WORKFLOW} inside the repository without symbolic links.")
    project = root.relative_to(repo).as_posix()
    # The value is also used in Actions expressions and upload-artifact globs.
    if "${{" in project or re.search(r"[\x00-\x1f*?!\[\]\\]", project):
        raise ValueError("Choose a simple app folder name without expressions or wildcard characters.")
    return path, TEMPLATE.replace("PROJECT_PATH", json.dumps(project, ensure_ascii=False))


def run(repo, *args, error, stdin=None):
    def invoke():
        return subprocess.run(
            args, check=False, cwd=repo, input=stdin, text=True, capture_output=True, timeout=180
        )

    result = invoke()
    # A new repository can expose the branch before Actions indexes the workflow.
    # Retry only an explicit lookup failure, never an ambiguous dispatch failure.
    if (
        result.returncode
        and args[:3] == ("gh", "workflow", "run")
        and "HTTP 404" in result.stderr
        and "not found on the default branch" in result.stderr
    ):
        print("Waiting for GitHub to find the workflow on the default branch…", flush=True)
        time.sleep(5)
        result = invoke()
    if result.returncode:
        reason = result.stderr.strip()
        raise ValueError(f"{error}\n{reason}" if reason else error)
    return result.stdout.strip()


def pushed_branch(app, simulator):
    repo = repository(app.root)
    path, expected = workflow(app.root)
    if not path.is_file():
        raise ValueError("Run pyside6-ios init --github, then commit and push the generated workflow.")
    contents = path.read_text()
    before, after = TEMPLATE.split("PROJECT_PATH")
    if contents.startswith(before) and contents.endswith(after) and contents != expected:
        raise ValueError(f"{WORKFLOW} builds another app. Check its project path before running it.")
    if simulator and "simulator:" not in contents:
        raise ValueError(
            f"{WORKFLOW} has no simulator input. Back it up, move it and run "
            "pyside6-ios init --github to generate the new version."
        )
    if not (repo / ".git").exists() or not shutil.which("git"):
        raise ValueError("Use Git to commit your app and push it to a GitHub repository first.")
    if not shutil.which("gh"):
        raise ValueError(
            "Install GitHub CLI from https://cli.github.com and run gh auth login, "
            "or open Actions → iPhone → Run workflow on GitHub."
        )

    def git(*args):
        return run(repo, "git", *args, error="Commit your app and set origin to its GitHub repository.")

    origin = git("remote", "get-url", "origin")
    match = re.fullmatch(
        r"(?:https://|(?:ssh://)?git@)github\.com[/:]([\w.-]+/[\w.-]+?)(?:\.git)?/?", origin
    )
    if not match:
        raise ValueError("Set the Git remote origin to your app's github.com repository.")
    name = match[1]
    branch = git("branch", "--show-current")
    if not branch:
        raise ValueError("Check out a branch before running the GitHub workflow.")
    sha = git("rev-parse", "HEAD")
    tracked = set(git("ls-files", "-z").split("\0"))
    changed = set(git("diff", "--name-only", "--no-renames", "-z", "HEAD").split("\0"))
    for relative in changed:
        file = repo / relative
        if relative and file.is_relative_to(app.root) and not file.exists():
            print(f"Warning — GitHub still has {relative}. This build uses the pushed copy.")
    files = [app.root / "pyproject.toml", app.root / ".python-version", path]
    files.extend(app.root / item for item in app.files())
    files.extend(recipe["script"] for recipe in app.recipes.values() if recipe["script"])
    for file in files:
        relative = file.relative_to(repo).as_posix()
        if relative not in tracked or relative in changed:
            raise ValueError(
                f"GitHub cannot see the local version of {relative}. Check git status and "
                ".gitignore, then commit and push the files you intend to ship."
            )
    remote = run(
        repo,
        "gh",
        "api",
        f"repos/{name}/git/ref/heads/{quote(branch, safe='/')}",
        "--jq",
        ".object.sha",
        error=f"Check gh auth login and push branch {branch} to origin.",
    )
    if remote != sha:
        raise ValueError(f"The local and GitHub commits differ. Sync {branch} with origin before building.")
    return name, branch, sha


def check_download(directory, app, simulator):
    if simulator:
        screen = directory / "dist/simulator/screen.png"
        if not screen.is_file() or not screen.read_bytes().startswith(b"\x89PNG\r\n\x1a\n"):
            raise ValueError("No simulator screenshot found. Check the workflow's launch step.")
        print(f"Open the simulator screenshot at {screen}")
        return
    ipa = directory / "dist" / f"{app.title}.ipa"
    if not ipa.is_file():
        raise ValueError(f"Missing {ipa.name}. Check the workflow's project path.")
    checksum = ipa.with_suffix(".ipa.sha256").read_text().split()
    with ipa.open("rb") as stream:
        if not checksum or hashlib.file_digest(stream, "sha256").hexdigest() != checksum[0]:
            raise ValueError(f"Checksum mismatch for {ipa.name}. Download ios-app again.")
    manifest = ipa.parent / "dependencies.json"
    if verify.read_manifest(manifest).get("bundle") != app.bundle:
        raise ValueError("Downloaded a different bundle ID. Check the workflow's project path.")
    verify.check_app(ipa, manifest)
    print(f"Re-sign {ipa} with your sideloader before installing it on an iPhone.")


def dispatch(app, simulator):
    name, branch, sha = pushed_branch(app, simulator)
    target = "simulator preview" if simulator else "IPA build"
    print(f"Starting {target} on {name} at {branch} ({sha[:8]})…", flush=True)
    inputs = {"simulator": "true"} if simulator else {}
    output = run(
        app.root,
        "gh",
        "workflow",
        "run",
        WORKFLOW.name,
        "--repo",
        name,
        "--ref",
        branch,
        "--json",
        stdin=json.dumps(inputs),
        error=f"Check that Actions is enabled and {WORKFLOW} is on your default branch. "
        "After the first push, GitHub may need a moment to find it.",
    )
    match = re.search(r"https://github\.com/[\w.-]+/[\w.-]+/actions/runs/(\d+)", output)
    if not match:
        print(
            f"Workflow requested. Follow it at https://github.com/{name}/actions and download "
            "the artifact there. Update gh to enable automatic downloads."
        )
        return
    url, run_id = match[0], match[1]
    print(f"Follow the run at {url}", flush=True)
    previous = None
    start = time.monotonic()
    while True:
        status = json.loads(
            run(
                app.root,
                "gh",
                "run",
                "view",
                run_id,
                "--repo",
                name,
                "--json",
                "headSha,status,conclusion",
                error=f"Check progress at {url}",
            )
        )
        if status["headSha"] != sha:
            raise ValueError(f"The branch changed before the build started. Check the commit at {url}.")
        if status["status"] == "completed":
            break
        elapsed = int(time.monotonic() - start) // 60
        if (status["status"], elapsed) != previous:
            previous = status["status"], elapsed
            progress = status["status"].replace("_", " ")
            print(f"GitHub build {progress}…" + (f" ({elapsed} min)" if elapsed else ""), flush=True)
        time.sleep(10)
    if status["conclusion"] != "success":
        raise ValueError(
            f"GitHub build ended with {status['conclusion']}. Open the failed step at {url} "
            f"or run gh run view {run_id} --repo {name} --log-failed."
        )
    directory = app.root / "dist" / "github" / run_id
    if directory.resolve() != directory:
        raise ValueError("Keep dist/github inside the project without symbolic links.")
    directory.mkdir(parents=True)
    artifact = "simulator-check" if simulator else "ios-app"
    print(f"Downloading {artifact}…", flush=True)
    run(
        app.root,
        "gh",
        "run",
        "download",
        run_id,
        "--repo",
        name,
        "--name",
        artifact,
        "--dir",
        directory,
        error=f"Download {artifact} manually from {url}.",
    )
    check_download(directory, app, simulator)
