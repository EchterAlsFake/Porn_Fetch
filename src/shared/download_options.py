"""Title templates and portable path components, independent of Qt/providers."""
from __future__ import annotations

import hashlib
import os
import re
import unicodedata
from pathlib import Path
from string import Template

PLACEHOLDERS = {"title", "author", "video_id", "index", "publish_date", "length", "output_path"}
VIDEO_EXTENSIONS = {".mp4", ".mkv", ".webm", ".mov", ".m4v", ".ts"}
# Descending order is part of the GUI's persisted preference indexes.
RESOLUTIONS = (2160, 1440, 1080, 720, 540, 480, 360, 250, 240, 144)


def title_path_errors(pattern: str) -> list[tuple[int, int, str]]:
    """Return offending ranges in source order without expanding any placeholders."""
    errors = []
    if ".." in pattern:
        # Match Path.parts on the host, including drive-relative Windows paths.
        path = pattern.replace("\\", "/") if os.name == "nt" else pattern
        drive = len(Path(pattern).drive)
        for match in re.finditer(r"(?:^|/)(\.\.)(?=/|\Z)", path[drive:]):
            errors.append((drive + match.start(1), drive + match.end(1),
                           "Title formatting cannot contain parent-folder traversal (..)."))
    if pattern.endswith(("/", "\\")):
        errors.append((len(pattern) - 1, len(pattern),
                       "Title formatting must end with a filename, not a folder separator."))
    return errors


def title_template(pattern: str) -> Template:
    template = Template(pattern or "$title")
    if not template.is_valid():
        raise ValueError("Invalid title template. Use $title or ${title}, and $$ for a literal dollar sign.")
    unknown = set(template.get_identifiers()) - PLACEHOLDERS
    if unknown:
        raise ValueError("Unknown title placeholder: " + ", ".join("$" + name for name in sorted(unknown)))
    if errors := title_path_errors(template.template):
        # A missing filename takes precedence over an invalid parent directory.
        raise ValueError(errors[-1][2])
    return template


def filename_component(value: object, fallback: str = "untitled", *, max_bytes: int = 240) -> str:
    """Keep Unicode names while replacing separators, controls and reserved names."""
    text = unicodedata.normalize("NFC", str(value))
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f\u202a-\u202e\u2066-\u2069]', "_", text).strip(" .")
    text = text or fallback
    if re.fullmatch(r"CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9]", text.split(".", 1)[0], re.IGNORECASE):
        text = "_" + text
    if len(text.encode("utf-8")) > max_bytes:
        suffix = Path(text).suffix
        suffix = suffix if len(suffix.encode("utf-8")) <= 12 else ""
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]
        stem = text[:-len(suffix)] if suffix else text
        budget = max_bytes - len(suffix.encode("utf-8")) - len(digest) - 1
        text = stem.encode("utf-8")[:budget].decode("utf-8", errors="ignore").rstrip(" .") + "_" + digest + suffix
    return text


def video_output_path(video, index: int, pattern: str, output_folder: str | Path) -> Path:
    template = title_template(pattern)
    base = Path(output_folder).expanduser().resolve()
    context = {"title": video.title or "untitled", "author": video.author or "unknown",
               "video_id": video.video_id or "unknown", "index": f"{index:02d}",
               "publish_date": video.publish_date.date().isoformat() if video.publish_date else "unknown",
               "length": str(video.length) if video.length is not None else "unknown"}
    # Only separators typed in the template may create directories; metadata
    # always occupies one component, including titles containing slashes.
    context = {key: filename_component(value) for key, value in context.items()}
    context["output_path"] = str(base)
    # Expand a home directory only when the user wrote it in the template;
    # a video titled "~" must remain inside the configured output folder.
    if template.template.startswith("~"):
        template = Template(str(Path(template.template).expanduser()))
    path = Path(template.substitute(context))
    if ".." in path.parts:
        raise ValueError("Title formatting cannot contain parent-folder traversal (..).")
    anchor, parts = base, path.parts
    if path.is_absolute():
        if not path.is_relative_to(base):
            anchor = Path(path.anchor)
        # Preserve literal directories in an absolute template. Sanitizing
        # an ancestor such as .cache would silently select a different tree.
        literal = Path(template.template)
        if literal.is_absolute():
            parent = Path(literal.anchor)
            for part in literal.parent.parts[1:]:
                if "$" in part:
                    break
                parent /= part
            if parent.is_relative_to(anchor):
                anchor = parent
        parts = path.relative_to(anchor).parts
    if not parts:
        raise ValueError("Title formatting must include a filename.")
    return anchor.joinpath(*(filename_component(part) for part in parts))


def is_redgifs_image(source) -> bool:
    return type(source).__module__.startswith("redgifs_api.") and getattr(type(source), "expected_type", None) == 2


def is_porntrex_image(source) -> bool:
    return type(source).__module__.startswith("porntrex_api.") and type(source).__name__ == "Image"


def is_image(source) -> bool:
    return is_redgifs_image(source) or is_porntrex_image(source)


async def porntrex_image_qualities(source) -> list[int]:
    await source.load_sources("dimensions")
    return [min(source.width, source.height)]


# Leave room for the RAW downloader's longest sibling on 255-byte filesystems.
MEDIA_NAME_BYTES = 255 - len(".raw-state.json.tmp")


def bounded_media_path(path: Path) -> Path:
    if len(path.name.encode("utf-8")) <= MEDIA_NAME_BYTES:
        return path
    return path.with_name(filename_component(path.name, max_bytes=MEDIA_NAME_BYTES))


def video_file_path(path: Path, source=None, *, bounded: bool = True) -> Path:
    """Dots in ordinary titles must not suppress the media extension."""
    if is_image(source):
        if path.suffix.casefold() in VIDEO_EXTENSIONS:
            path = path.with_suffix(".jpg")
        elif path.suffix.casefold() not in {".jpg", ".jpeg"}:
            path = Path(str(path) + ".jpg")
    elif path.suffix.casefold() not in VIDEO_EXTENSIONS:
        path = Path(str(path) + ".mp4")
    return bounded_media_path(path) if bounded else path
