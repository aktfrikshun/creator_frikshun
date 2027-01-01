"""Deterministic bounded migration of path references; no I/O or DB writes.

Run mapping on an isolated restored DB only, inside a transaction, before
starting the web application. It is intentionally strict: unknown roots
must be investigated, not guessed. Preserve HTTP(S) media URLs.
"""
from pathlib import PurePosixPath, Path
import os

LEGACY_UPLOADS = "/Users/allentaylor/src/creator_frikshun/instance/uploads"
LEGACY_ARCHIVE = "/Users/allentaylor/src/frikshun_marketing/archives/chloe-katastrophe"
LEGACY_STUDIO = "/Users/allentaylor/src/frikshun_image_studio"

def archive_root():
    return Path(os.environ.get("CREATOR_ARCHIVE_ROOT", LEGACY_ARCHIVE))

def studio_root():
    return Path(os.environ.get("CREATOR_STUDIO_ROOT", LEGACY_STUDIO))

def _parts(path):
    if "\x00" in path or "\\" in path or "//" in path or any(p in (".", "..") for p in path.split("/")):
        raise ValueError("Invalid or traversing path")
    return PurePosixPath(path)

def map_path(value, *, allow_url=False, uploads="/app/instance/uploads",
             archive="/app/canon/archive", studio="/app/canon/studio"):
    """Map an exact legacy root or known relative uploads path; reject all else."""
    if value is None or value == "":
        return value
    if not isinstance(value, str):
        raise ValueError("Path must be a string")
    if allow_url and value.startswith(("https://", "http://")):
        return value
    path = _parts(value)
    roots = ((LEGACY_UPLOADS, uploads), (LEGACY_ARCHIVE, archive), (LEGACY_STUDIO, studio),
             (uploads, uploads), (archive, archive), (studio, studio),
             ("instance/uploads", uploads), ("uploads", uploads))
    for original, target in roots:
        root = _parts(original)
        if not _parts(target).is_absolute():
            raise ValueError("Target root must be absolute")
        try:
            remainder = path.relative_to(root)
        except ValueError:
            continue
        if not remainder.parts:
            raise ValueError("Record must reference a file, not root")
        return str(_parts(target) / remainder)
    raise ValueError("Unknown path root")

PATH_KEYS = {"path", "media_path", "fanvue_media_path", "source_path", "storage_path", "local_path",
             "draft_path", "metadata_path"}
PATH_LIST_KEYS = {"frame_paths"}

def map_metadata(value, **kwargs):
    """Map only recognized path-valued metadata keys; don't rewrite prose."""
    if isinstance(value, list):
        return [map_metadata(v, **kwargs) for v in value]
    if isinstance(value, dict):
        mapped = {}
        for key, item in value.items():
            if key in PATH_KEYS:
                mapped[key] = map_path(item, allow_url=True, **kwargs)
            elif key in PATH_LIST_KEYS:
                if item is None:
                    mapped[key] = None
                elif isinstance(item, list):
                    mapped[key] = [map_path(v, allow_url=True, **kwargs) for v in item]
                else:
                    raise ValueError("Path list must be a list")
            else:
                mapped[key] = map_metadata(item, **kwargs)
        return mapped
    return value

def verify_file(root, path):
    """Verify a mapped file exists under root; disallow symlinks along its path."""
    _parts(str(root)); _parts(str(path))
    root, path = Path(root), Path(path)
    relative = path.relative_to(root)
    checked = root
    if checked.is_symlink():
        raise ValueError("Symlink root")
    for part in relative.parts:
        checked = checked / part
        if checked.is_symlink():
            raise ValueError("Symlink in mapped path")
    if not checked.is_file():
        raise ValueError("Mapped file missing")
    return checked
