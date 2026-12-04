"""Core validation, inspection, and permanent deletion logic for SSH Cleaner."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import shutil
import stat
import sys
from typing import Iterable


PROTECTED_PATHS = {
    Path("/"),
    Path("/bin"),
    Path("/boot"),
    Path("/dev"),
    Path("/etc"),
    Path("/home"),
    Path("/lib"),
    Path("/lib64"),
    Path("/opt"),
    Path("/proc"),
    Path("/root"),
    Path("/run"),
    Path("/sbin"),
    Path("/srv"),
    Path("/sys"),
    Path("/tmp"),
    Path("/usr"),
    Path("/var"),
}


class UnsafeTargetError(ValueError):
    """Raised when a target path fails safety validation."""


@dataclass(frozen=True)
class EntryInfo:
    """Metadata for a single top-level item inside an SSH directory."""

    name: str
    path: Path
    kind: str  # "file", "dir", "symlink", or "other"
    size_bytes: int
    child_count: int = 0


@dataclass(frozen=True)
class DirectorySummary:
    """Inspection summary for an SSH directory."""

    path: Path
    exists: bool
    is_dir: bool
    is_symlink: bool
    file_count: int
    dir_count: int
    symlink_count: int
    total_bytes: int
    entries: list[EntryInfo]


@dataclass(frozen=True)
class DeletionResult:
    """Outcome of a permanent deletion operation."""

    success: bool
    deleted_paths: list[str]
    errors: list[str]
    bytes_freed: int


def get_default_ssh_dir() -> Path:
    """Return the current user's default ~/.ssh path."""
    return Path.home() / ".ssh"


def normalize_input_path(raw_path: str) -> Path:
    """Expand ~ and normalize parent segments without dereferencing a final symlink."""
    expanded = Path(raw_path.strip()).expanduser()
    if not expanded.is_absolute():
        expanded = Path.cwd() / expanded
    return expanded.parent.resolve() / expanded.name


def is_standard_ssh_name(target: Path) -> bool:
    """Return True if the directory name clearly looks like an SSH directory."""
    lowered = target.name.lower()
    return lowered == ".ssh" or "ssh" in lowered


def validate_target_dir(raw_path: str) -> tuple[bool, Path | None, str]:
    """Validate that raw_path points to a real, non-protected directory."""
    if not raw_path or not raw_path.strip():
        return False, None, "Please enter or select an SSH directory path."

    target = normalize_input_path(raw_path)

    if target.is_symlink():
        return (
            False,
            target,
            f"Target is a symbolic link ({target}); refusing to delete through a symlink.",
        )

    if not target.exists():
        return False, target, f"Directory does not exist: {target}"

    if not target.is_dir():
        return False, target, f"Target is not a directory: {target}"

    resolved = target.resolve()
    home_resolved = Path.home().resolve()
    protected = {p.resolve() for p in PROTECTED_PATHS if p.exists()} | PROTECTED_PATHS | {home_resolved}

    if resolved in protected:
        return False, target, f"Refusing to delete protected system or home directory: {resolved}"

    # Also block any ancestor of $HOME (e.g., /home/<user> parent or root).
    if resolved in home_resolved.parents:
        return False, target, f"Refusing to delete ancestor of home directory: {resolved}"

    return True, target, ""


def _dir_stats_no_follow(directory: Path) -> tuple[int, int, int, int]:
    """Return (files, dirs, symlinks, total_bytes) recursively without following symlinks."""
    files = 0
    dirs = 0
    symlinks = 0
    total_bytes = 0

    stack = [directory]
    while stack:
        current = stack.pop()
        try:
            with os.scandir(current) as it:
                for entry in it:
                    if entry.is_symlink():
                        symlinks += 1
                    elif entry.is_dir(follow_symlinks=False):
                        dirs += 1
                        stack.append(Path(entry.path))
                    elif entry.is_file(follow_symlinks=False):
                        files += 1
                        try:
                            total_bytes += entry.stat(follow_symlinks=False).st_size
                        except OSError:
                            pass
        except OSError:
            pass

    return files, dirs, symlinks, total_bytes


def inspect_ssh_dir(target: Path) -> DirectorySummary:
    """Inspect an SSH directory and list its top-level entries safely."""
    if target.is_symlink():
        return DirectorySummary(
            path=target,
            exists=target.exists(),
            is_dir=False,
            is_symlink=True,
            file_count=0,
            dir_count=0,
            symlink_count=0,
            total_bytes=0,
            entries=[],
        )

    if not target.exists() or not target.is_dir():
        return DirectorySummary(
            path=target,
            exists=target.exists(),
            is_dir=False,
            is_symlink=False,
            file_count=0,
            dir_count=0,
            symlink_count=0,
            total_bytes=0,
            entries=[],
        )

    entries: list[EntryInfo] = []
    total_files = 0
    total_dirs = 0
    total_symlinks = 0
    total_bytes = 0

    with os.scandir(target) as it:
        raw_entries = sorted(it, key=lambda e: (not e.is_dir(follow_symlinks=False), e.name.lower()))

    for entry in raw_entries:
        entry_path = Path(entry.path)
        if entry.is_symlink():
            total_symlinks += 1
            entries.append(EntryInfo(name=entry.name, path=entry_path, kind="symlink", size_bytes=0))
        elif entry.is_dir(follow_symlinks=False):
            total_dirs += 1
            sub_files, sub_dirs, sub_links, sub_bytes = _dir_stats_no_follow(entry_path)
            total_files += sub_files
            total_dirs += sub_dirs
            total_symlinks += sub_links
            total_bytes += sub_bytes
            entries.append(
                EntryInfo(
                    name=entry.name,
                    path=entry_path,
                    kind="dir",
                    size_bytes=sub_bytes,
                    child_count=sub_files + sub_dirs + sub_links,
                )
            )
        elif entry.is_file(follow_symlinks=False):
            total_files += 1
            try:
                size = entry.stat(follow_symlinks=False).st_size
            except OSError:
                size = 0
            total_bytes += size
            entries.append(EntryInfo(name=entry.name, path=entry_path, kind="file", size_bytes=size))
        else:
            entries.append(EntryInfo(name=entry.name, path=entry_path, kind="other", size_bytes=0))

    return DirectorySummary(
        path=target,
        exists=True,
        is_dir=True,
        is_symlink=False,
        file_count=total_files,
        dir_count=total_dirs,
        symlink_count=total_symlinks,
        total_bytes=total_bytes,
        entries=entries,
    )


def _handle_readonly_and_retry(func, path: str, _exc: BaseException) -> None:
    """Make read-only files/directories writable by owner and retry removal."""
    target = Path(path)
    parent = target.parent
    try:
        if parent.exists() and not parent.is_symlink():
            os.chmod(parent, stat.S_IMODE(parent.stat().st_mode) | stat.S_IWUSR | stat.S_IXUSR)
        if target.exists() and not target.is_symlink():
            mode = stat.S_IMODE(target.stat().st_mode) | stat.S_IWUSR
            if target.is_dir():
                mode |= stat.S_IRUSR | stat.S_IXUSR
            os.chmod(target, mode)
    except OSError:
        pass
    func(path)


def _rmtree_safe(path: Path) -> None:
    """Remove a directory tree permanently, handling read-only permissions."""
    if sys.version_info >= (3, 12):
        shutil.rmtree(path, onexc=_handle_readonly_and_retry)
    else:  # pragma: no cover
        def _onerror(func, p, exc_info):
            _handle_readonly_and_retry(func, p, exc_info[1])
        shutil.rmtree(path, onerror=_onerror)


def permanently_delete_directory(raw_path: str, confirm_non_ssh: bool = False) -> DeletionResult:
    """Permanently delete an entire SSH directory and everything inside it."""
    ok, target, err = validate_target_dir(raw_path)
    if not ok or target is None:
        raise UnsafeTargetError(err)

    if not is_standard_ssh_name(target) and not confirm_non_ssh:
        raise UnsafeTargetError(
            f"Directory name '{target.name}' is not named '.ssh'. Explicit confirmation is required."
        )

    summary = inspect_ssh_dir(target)
    try:
        _rmtree_safe(target)
    except OSError as exc:
        return DeletionResult(
            success=False,
            deleted_paths=[],
            errors=[f"Failed to delete {target}: {exc}"],
            bytes_freed=0,
        )

    return DeletionResult(
        success=True,
        deleted_paths=[str(target)],
        errors=[],
        bytes_freed=summary.total_bytes,
    )


def permanently_delete_entries(raw_path: str, entry_names: Iterable[str]) -> DeletionResult:
    """Permanently delete specific files, symlinks, or subdirectories inside target."""
    ok, target, err = validate_target_dir(raw_path)
    if not ok or target is None:
        raise UnsafeTargetError(err)

    names = [name for name in entry_names if name]
    if not names:
        return DeletionResult(success=False, deleted_paths=[], errors=["No items selected."], bytes_freed=0)

    resolved_target = target.resolve()
    deleted_paths: list[str] = []
    errors: list[str] = []
    bytes_freed = 0

    for name in names:
        if "/" in name or "\\" in name or name in {".", ".."}:
            errors.append(f"Invalid item name: {name}")
            continue

        item = target / name
        if item.parent.resolve() != resolved_target:
            errors.append(f"Path escapes target directory: {item}")
            continue

        if not item.exists() and not item.is_symlink():
            errors.append(f"Item not found: {item}")
            continue

        try:
            if item.is_symlink() or not item.is_dir():
                size = 0 if item.is_symlink() else item.stat(follow_symlinks=False).st_size
                try:
                    item.unlink()
                except PermissionError:
                    os.chmod(target, stat.S_IMODE(target.stat().st_mode) | stat.S_IWUSR | stat.S_IXUSR)
                    if not item.is_symlink():
                        os.chmod(item, stat.S_IMODE(item.stat().st_mode) | stat.S_IWUSR)
                    item.unlink()
                bytes_freed += size
                deleted_paths.append(str(item))
            else:
                _, _, _, sub_bytes = _dir_stats_no_follow(item)
                _rmtree_safe(item)
                bytes_freed += sub_bytes
                deleted_paths.append(str(item))
        except OSError as exc:
            errors.append(f"Failed to delete {item}: {exc}")

    return DeletionResult(
        success=len(errors) == 0 and len(deleted_paths) > 0,
        deleted_paths=deleted_paths,
        errors=errors,
        bytes_freed=bytes_freed,
    )


def format_bytes(num_bytes: int) -> str:
    """Format byte sizes into human-readable units."""
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024.0 or unit == "GB":
            return f"{int(size)} B" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024.0
    return f"{num_bytes} B"
