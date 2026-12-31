"""Read app settings without importing the user's project."""

import ast
import json
import re
import shutil
import sys
import tomllib
from pathlib import Path

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet

from . import github as actions
from . import kit, stage
from .stage import project_recipes, relative

# Use the most recently reviewed kit for new projects.
PYTHON = max(kit.RUNTIMES, key=lambda v: tuple(map(int, v.split("."))))
QT = max(
    (key.split("-")[0] for key in kit.MANIFESTS if key.endswith("-cp315")),
    key=lambda v: tuple(map(int, v.split("."))),
)
HERE = Path(__file__).parent
STARTER = HERE / "starter" if (HERE / "starter").exists() else HERE.parent / "scripts/examples/hello"


def starter_dependencies(root):
    path = root / "requirements.txt"
    dependencies = []
    if path.is_file():
        for number, line in enumerate(path.read_text(encoding="utf-8-sig").splitlines(), 1):
            line = re.sub(r"\s+#.*", "", line.strip())
            if not line or line.startswith("#"):
                continue
            try:
                req = Requirement(line)
                if req.url or line.endswith("\\"):
                    raise ValueError
            except ValueError:
                raise ValueError(
                    f"Cannot import requirements.txt line {number}. Use one package per line "
                    "or create pyproject.toml with [project] dependencies for iOS first."
                ) from None
            dependencies.append(req)
    if not any(stage.normalize(r.name) == "pyside6" for r in dependencies):
        dependencies.insert(0, Requirement(f"PySide6=={QT}"))
    return json.dumps([str(req) for req in dependencies], ensure_ascii=False)


def initialize(root, bundle_id=None, github=False):
    if root.is_file():
        raise ValueError(f'Pass the app folder to init, for example pyside6-ios init "{root.parent}".')
    root.mkdir(parents=True, exist_ok=True)
    name = re.sub("[^A-Za-z0-9]", "", root.name) or "Hello"
    if not name[0].isalpha():
        name = "App" + name
    files = {}
    if not (root / "pyproject.toml").exists():
        bundle_id = bundle_id or f"org.example.{name}"
        validate_bundle(bundle_id)
        dependencies = starter_dependencies(root)
        files[root / "pyproject.toml"] = f'''[project]
name = "{name}"
version = "1.0.0"
requires-python = ">=3.15,<3.16"
dependencies = {dependencies}

[tool.pyside6-ios]
bundle-id = "{bundle_id}"
'''
        candidates = [p for p in ("app.py", "src/main.py", "src/app.py") if (root / p).is_file()]
        if not (root / "main.py").exists() and len(candidates) == 1:
            files[root / "pyproject.toml"] += f'entry = "{candidates[0]}"\n'
        elif (
            not any(root.glob("*.py"))
            and not any(root.glob("*/*.py"))
            and not (root / "src").exists()
            and not (root / "Main.qml").exists()
        ):
            for asset in ("main.py", "Main.qml"):
                files[root / asset] = (STARTER / asset).read_text()
        if (root / "requirements.txt").is_file():
            print("Imported requirements.txt once. Edit dependencies in pyproject.toml from now on.")
    elif bundle_id:
        raise ValueError("Set bundle-id under [tool.pyside6-ios] in your existing pyproject.toml.")
    elif (root / "requirements.txt").is_file():
        print(
            "Using dependencies from the existing pyproject.toml. Changes to requirements.txt are ignored."
        )
    if not (root / ".python-version").exists():
        files[root / ".python-version"] = PYTHON + "\n"
    ignore = root / ".gitignore"
    if not ignore.exists():
        files[ignore] = ".pyside6-ios/\ndist/\n.venv/\n__pycache__/\n.env\n"
    elif not {".pyside6-ios/", "dist/"} <= set(ignore.read_text().splitlines()):
        print("Keep build files out of Git. Check that .gitignore covers .pyside6-ios/ and dist/.")
    if github:
        path, template = actions.workflow(root)
        if not path.exists():
            files[path] = template
        elif path.read_text() != template:
            print(
                f"Kept your existing {path}. Check its project path and simulator input before running it."
            )
    for path, content in files.items():
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("x", encoding="utf-8") as stream:
            stream.write(content)
        print(f"Created {path}")
    if not files:
        print("Kept all existing files.")
    folder = "" if root == Path.cwd().resolve() else f' --project "{root}"'
    print(f"Check iPhone dependencies with pyside6-ios check{folder}")
    if github:
        print(f"Check simulator dependencies with pyside6-ios check --simulator{folder}")
        print(
            "Push your app, .python-version and pyproject.toml to GitHub. "
            "Include .github/workflows/iphone.yml on your default branch."
        )


def validate_bundle(value):
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z0-9-]+(?:\.[a-zA-Z0-9-]+)+", value):
        raise ValueError("Use a bundle ID such as com.example.Hello.")


def read_settings(root):
    try:
        data = tomllib.loads((root / "pyproject.toml").read_text())
    except tomllib.TOMLDecodeError as error:
        raise ValueError(f"Check pyproject.toml. {error}") from None
    metadata = data.get("project")
    if (
        not isinstance(metadata, dict)
        or not isinstance(metadata.get("name"), str)
        or not metadata["name"].strip()
    ):
        raise ValueError(
            'Add a [project] table with name = "MyApp" and dependencies = '
            f'["PySide6=={QT}"] in pyproject.toml.'
        )
    tools = data.get("tool", {})
    settings = tools.get("pyside6-ios", {}) if isinstance(tools, dict) else None
    if not isinstance(settings, dict):
        raise TypeError("Use a [tool.pyside6-ios] table in pyproject.toml.")
    lists = {"include", "modules", "extras", "exclude"}
    allowed = lists | {"entry", "bundle-id", "version", "recipes"}
    if unknown := settings.keys() - allowed:
        raise ValueError(
            f"Unknown [tool.pyside6-ios] setting {min(unknown)!r}. "
            f"Choose from {', '.join(sorted(allowed))}."
        )
    for key in lists:
        stage.string_list(settings.get(key, []), f"[tool.pyside6-ios] {key}")
    return metadata, settings


def check_bindings(metadata, settings):
    bindings = []
    excluded = set(map(stage.normalize, settings.get("exclude", [])))
    for text in stage.selected_requirements(metadata, settings):
        try:
            req = Requirement(text)
        except ValueError as error:
            raise ValueError(f"Invalid dependency in pyproject.toml. {error}") from None
        if stage.normalize(req.name) in stage.QT_DISTRIBUTIONS:
            if not req.marker or req.marker.evaluate(
                {
                    "sys_platform": "ios",
                    "platform_system": "iOS",
                    "platform_machine": "arm64",
                    "os_name": "posix",
                }
            ):
                bindings.append(req)
        elif req.url and stage.normalize(req.name) not in excluded:
            raise ValueError(
                f"Use a package index version of {req.name}. Direct URLs cannot be staged for iOS."
            )
    if not any(r.name.lower() == "pyside6" for r in bindings):
        raise ValueError(f'Add "PySide6=={QT}" to [project] dependencies for iOS in pyproject.toml.')
    if any(QT not in r.specifier or r.url for r in bindings):
        raise ValueError(f"This kit provides PySide6 and Shiboken {QT}. Check your Qt requirements.")


def validate_modules(selected):
    if not selected or not all(re.fullmatch(r"[A-Za-z0-9]+", m) for m in selected):
        raise ValueError('Use Qt module names such as ["Core", "Gui", "Widgets"].')
    inventory = HERE / "matrix-validation.json"
    if not inventory.is_file():
        inventory = HERE.parent / "scripts/matrix-validation.json"
    kit = json.loads(inventory.read_text())["target_inventories"]["ios_arm64"]
    available = set(kit["bindings"]) | {"QmlFeatures", "Asyncio"}
    if missing := set(selected) - available:
        name = min(missing)
        if name.startswith("Qt") and name[2:] in available:
            raise ValueError(f'Use "{name[2:]}" instead of "{name}" in [tool.pyside6-ios] modules.')
        raise ValueError(
            f"Qt{name} is unavailable in this iOS kit. Check PySide6 imports and modules "
            "in [tool.pyside6-ios]."
        )


class Project:
    def __init__(self, root):
        self.root = root
        if root.is_file():
            raise ValueError(
                f'Pass the app folder instead of {root.name}. Try pyside6-ios check "{root.parent}".'
            )
        if not root.is_dir():
            raise ValueError(
                f"Cannot find app folder {root}. Check the path or run pyside6-ios init to create it."
            )
        if not all((root / p).is_file() for p in ("pyproject.toml", ".python-version")):
            raise ValueError("Run pyside6-ios init in the folder containing your app first.")
        metadata, self.settings = read_settings(root)
        settings = self.settings
        check_bindings(metadata, settings)
        python = (root / ".python-version").read_text().strip()
        if python != PYTHON:
            raise ValueError(
                f"Your .python-version contains {python!r}. Set it to {PYTHON} for this iOS kit."
            )
        constraint = metadata.get("requires-python", "")
        if not isinstance(constraint, str) or python not in SpecifierSet(constraint):
            raise ValueError(f"requires-python in pyproject.toml must allow Python {PYTHON}.")
        if sys.version.split()[0] != python:
            raise ValueError(f"Reinstall pyside6-ios-toolchain with --python {python}.")
        self.python, self.qt, self.tag, _ = kit.versions(root, qt=QT)
        self.title = re.sub("[^a-zA-Z0-9]", "", metadata["name"])
        if not self.title or not self.title[0].isalpha():
            self.title = "App" + self.title
        self.bundle = settings.get("bundle-id", "org.example." + self.title)
        validate_bundle(self.bundle)
        self.version = settings.get("version", metadata.get("version", "1.0"))
        if not isinstance(self.version, str) or not re.fullmatch(r"[0-9]+(?:\.[0-9]+){0,2}", self.version):
            raise ValueError('Set version = "1.0.0" in [tool.pyside6-ios] for a numeric iOS version.')
        self.entry = relative(settings.get("entry", "main.py"))
        self.recipes = project_recipes(root, settings.get("recipes", {}))

    def files(self):
        if not (self.root / self.entry).is_file() or self.entry.suffix != ".py":
            raise ValueError(
                f'Cannot find {self.entry}. Set entry = "app.py" under [tool.pyside6-ios] '
                "in pyproject.toml, using your Python file's path."
            )
        include = self.settings.get("include", ["*.py", "*.qml", "src", "assets", "qml"])
        selected = {self.entry}
        for pattern in include:
            if not relative(pattern).parts:
                raise ValueError("List the files and folders to bundle in include.")
            matched = False
            for item in self.root.glob(pattern):
                matched = True
                if item.is_symlink():
                    continue
                for path in item.rglob("*") if item.is_dir() else [item]:
                    selected.add(path.relative_to(self.root))
            if not matched and "include" in self.settings:
                raise ValueError(f"No match for {pattern!r}. Check include in [tool.pyside6-ios].")
        for item in sorted(selected):
            path = self.root / item
            if (
                not path.is_file()
                or path.resolve() != path
                or any(
                    p.startswith(".") or p in {"__pycache__", "dist", "build", "deployment", "venv"}
                    for p in item.parts
                )
                or item.suffix.lower() in {".pem", ".key", ".p12", ".pyc", ".so", ".dylib"}
            ):
                if item == self.entry:
                    raise ValueError("Use a regular Python file inside your project for entry.")
                continue
            if item == Path("main.py") and self.entry != item:
                continue
            if item.parts[0].casefold() in {"packages", "frameworks", "info.plist", self.title.casefold()}:
                raise ValueError(f"Choose another location for {item}. Xcode owns this path.")
            yield item

    def missing_imports(self, payload, vendor):
        """Flag direct entry imports without importing the app or using host site-packages."""
        imports = set()
        for node in ast.parse((payload / self.entry).read_bytes()).body:
            if isinstance(node, ast.Import):
                imports.update(alias.name.split(".")[0] for alias in node.names)
            elif isinstance(node, ast.ImportFrom) and not node.level and node.module:
                imports.add(node.module.split(".")[0])
        available = set(sys.stdlib_module_names) | {"PySide6", "shiboken6", "__feature__"}
        for folder in (payload, (payload / self.entry).parent, vendor):
            for path in folder.iterdir():
                if path.is_dir() or path.suffix in {".py", ".so"}:
                    available.add(path.name.split(".")[0])
        return sorted(imports - available)

    def copy_app(self, destination):
        destination.mkdir()
        modules = {"Core", "Gui"}
        styles = set()
        qml_styles = set()
        for item in self.files():
            target = destination / item
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(self.root / item, target)
            if item.suffix == ".py":
                tree = ast.parse(target.read_bytes(), filename=str(item))
                for node in ast.walk(tree):
                    if (
                        isinstance(node, ast.Call)
                        and isinstance(node.func, ast.Attribute)
                        and node.func.attr == "setStyle"
                        and isinstance(node.func.value, ast.Name)
                        and node.func.value.id == "QQuickStyle"
                        and node.args
                        and isinstance(node.args[0], ast.Constant)
                        and isinstance(node.args[0].value, str)
                    ):
                        styles.add(node.args[0].value)
                    if isinstance(node, ast.ImportFrom) and node.module == "PySide6":
                        modules.update(a.name[2:] for a in node.names if a.name.startswith("Qt"))
                    if isinstance(node, (ast.Import, ast.ImportFrom)):
                        for package in (
                            [node.module or ""]
                            if isinstance(node, ast.ImportFrom)
                            else [a.name for a in node.names]
                        ):
                            if package.startswith("PySide6.Qt"):
                                modules.add(package.split(".")[1][2:])
            if item.suffix == ".qml":
                qml_styles.update(
                    re.findall(r"^\s*import\s+QtQuick\.Controls\.(\w+)", target.read_text(), re.MULTILINE)
                )
                modules.update(["Network", "Qml", "Quick", "QuickControls2", "OpenGL", "Svg"])
        for style in sorted(styles - qml_styles - {"Basic", "iOS"}):
            print(
                f"Warning — Qt may skip the {style} style during static linking. "
                f"Add 'import QtQuick.Controls.{style}' to your QML or use the default iOS style."
            )
        if self.entry != Path("main.py"):
            (destination / "main.py").write_text(
                "import runpy, sys\nfrom pathlib import Path\n"
                f"entry = Path(__file__).parent / {self.entry.as_posix()!r}\n"
                'sys.path.insert(0, str(entry.parent))\nrunpy.run_path(str(entry), run_name="__main__")\n'
            )
        selected = self.settings.get("modules", sorted(modules))
        validate_modules(selected)
        if "Asyncio" in selected:
            # QtAsyncio is Python code using QtCore. There is no libQtAsyncio.a.
            selected = sorted((set(selected) - {"Asyncio"}) | {"Core"})
        return selected
