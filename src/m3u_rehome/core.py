"""Conservative path relocation; no media files or source playlists are modified."""

from __future__ import annotations

import hashlib
import json
import os
import re
import stat
import unicodedata
from collections import defaultdict
from pathlib import Path, PurePosixPath
from urllib.parse import unquote, urlsplit

MAX_PLAYLIST = 8 * 1024 * 1024
MAX_PLAN = 32 * 1024 * 1024
MAX_FILES = 100_000
MAX_ENTRIES = 100_000
MAX_COMPARISONS = 2_000_000


class InputError(ValueError):
    """Unreadable, unsupported or stale input."""


class UnresolvedError(ValueError):
    """A repair plan still contains missing or ambiguous local references."""


def reparse(path: Path) -> bool:
    return path.is_symlink() or bool(
        getattr(path.lstat(), "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    )


def relative_path(value) -> bool:
    return (
        isinstance(value, str)
        and bool(value)
        and len(value) <= 4096
        and not any(c in value for c in "\\\r\n\x00")
        and not PurePosixPath(value).is_absolute()
        and not re.match(r"^[A-Za-z]:", value)
        and all(c not in {"", ".", ".."} for c in value.split("/"))
    )


def receipt(path: Path) -> dict:
    if not path.is_file() or reparse(path):
        raise InputError("selected file must be a regular non-symlink file")
    before = path.stat()
    digest = hashlib.sha256()
    size = 0
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
            size += len(chunk)
    after = path.stat()
    if (before.st_size, before.st_mtime_ns) != (
        after.st_size,
        after.st_mtime_ns,
    ) or size != before.st_size:
        raise InputError("selected file changed while hashing")
    return {"size": size, "sha256": digest.hexdigest()}


def read_playlist(path: Path) -> tuple[bytes, list[bytes], dict[int, str]]:
    if not path.is_file() or reparse(path):
        raise InputError("playlist must be an existing regular, non-symlink UTF8 file")
    with path.open("rb") as stream:
        raw = stream.read(MAX_PLAYLIST + 1)
    if len(raw) > MAX_PLAYLIST:
        raise InputError("playlist exceeds 8 MiB")
    lines = raw.splitlines(keepends=True)
    entries = {}
    for number, line in enumerate(lines, 1):
        text = line.rstrip(b"\r\n").decode("utf-8-sig" if number == 1 else "utf-8", errors="strict")
        if "\x00" in text:
            raise InputError("playlist contains a NUL byte")
        if text.startswith("#EXT-X-"):
            raise InputError("HLS playlists are unsupported; use a local-file M3U/M3U8")
        if not text.strip() or text.startswith("#"):
            continue
        if len(text) > 4096:
            raise InputError("playlist path exceeds 4096 characters")
        entries[number] = text
        if len(entries) > MAX_ENTRIES:
            raise InputError("playlist entry count exceeds limit")
    if not entries:
        raise InputError("playlist has no entries")
    return raw, lines, entries


def parts_for(value: str) -> tuple[str, ...] | None:
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", value):
        parsed = urlsplit(value)
        if parsed.scheme.lower() != "file":
            return None  # Remote/other URI references are opaque and never fetched.
        if parsed.query or parsed.fragment:
            raise InputError("file URI must encode literal #/? characters")
        value = unquote(parsed.path, encoding="utf-8", errors="strict")
    value = value.replace("\\", "/")
    value = re.sub(r"^[A-Za-z]:", "", value)
    return tuple(p for p in value.split("/") if p not in {"", "."})


def inventory(root: Path) -> list[str]:
    if not root.is_dir() or reparse(root):
        raise InputError("library must be an existing non-symlink directory")
    files = []

    def fail(error):
        raise InputError("library enumeration was incomplete") from error

    for directory, dirs, names in os.walk(root, followlinks=False, onerror=fail):
        for name in sorted(dirs + names):
            path = Path(directory) / name
            if reparse(path):
                raise InputError(
                    "library contains a symlink/reparse point; scan a plain completed tree"
                )
            relative = path.relative_to(root).as_posix()
            if not relative_path(relative):
                raise InputError("library contains an unsupported path")
            if name in names:
                if not path.is_file():
                    raise InputError("library contains a non-regular file")
                files.append(relative)
                if len(files) > MAX_FILES:
                    raise InputError("library exceeds 100,000 files")
    return sorted(files)


def plan(
    source: Path,
    library: Path,
    *,
    min_suffix: int = 2,
    fold_case: bool = False,
    normalize_unicode: bool = False,
    choices: dict[int, str] | None = None,
) -> dict:
    if type(min_suffix) is not int or not 1 <= min_suffix <= 64:
        raise InputError("minimum suffix must be 1..64 components")
    raw, _, entries = read_playlist(source)
    files = inventory(library)
    choices = choices or {}
    if choices.keys() - entries.keys():
        raise InputError("explicit mapping refers to a non-entry line")

    def norm(value):
        if normalize_unicode:
            value = unicodedata.normalize("NFC", value)
        return value.casefold() if fold_case else value

    index = defaultdict(list)
    for relative in files:
        parts = tuple(norm(p) for p in relative.split("/"))
        index[parts[-1]].append((relative, parts))
    cache = {}
    hashes = {}
    results = []
    comparisons = 0
    for line, original in entries.items():
        source_parts = parts_for(original)
        item = {"line": line, "original": original}
        if source_parts is None:
            if line in choices:
                raise InputError("explicit mappings cannot replace remote references")
            results.append({**item, "status": "remote"})
            continue
        normalized = tuple(norm(p) for p in source_parts)
        if normalized not in cache:
            candidates = []
            best = 0
            for relative, target_parts in index.get(normalized[-1] if normalized else "", []):
                comparisons += 1
                if comparisons > MAX_COMPARISONS:
                    raise InputError(
                        "matching exceeds 2,000,000 comparisons; narrow the library root"
                    )
                score = 0
                for left, right in zip(reversed(normalized), reversed(target_parts), strict=False):
                    if left != right:
                        break
                    score += 1
                if score > best:
                    best, candidates = score, [relative]
                elif score == best:
                    candidates.append(relative)
            cache[normalized] = (best, candidates if best >= min_suffix else [])
        score, candidates = cache[normalized]
        chosen = choices.get(line)
        if chosen is not None and chosen not in candidates:
            raise InputError(
                "explicit mapping must select one of the best candidates in a fresh plan"
            )
        if chosen is None and len(candidates) == 1:
            chosen = candidates[0]
        if chosen is None:
            results.append(
                {
                    **item,
                    "status": "ambiguous" if candidates else "missing",
                    "suffix_components": score,
                    "candidates": candidates,
                }
            )
            continue
        if chosen not in hashes:
            hashes[chosen] = receipt(library / chosen)
        results.append(
            {
                **item,
                "status": "matched",
                "suffix_components": score,
                "candidates": candidates,
                "selected": chosen,
                "receipt": hashes[chosen],
            }
        )
    return {
        "schema": 1,
        "source": {
            "path": str(source.resolve()),
            "size": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
        },
        "library": str(library.resolve()),
        "settings": {
            "min_suffix": min_suffix,
            "fold_case": fold_case,
            "normalize_unicode": normalize_unicode,
        },
        "entries": results,
        "ready": all(x["status"] in {"matched", "remote"} for x in results),
    }


def load_plan(path: Path) -> dict:
    with path.open("rb") as stream:
        raw = stream.read(MAX_PLAN + 1)
    if len(raw) > MAX_PLAN:
        raise InputError("plan exceeds 32 MiB")
    try:
        data = json.loads(raw)
        if type(data) is not dict or type(data.get("schema")) is not int or data["schema"] != 1:
            raise ValueError
        source = data["source"]
        if (
            not isinstance(source["path"], str)
            or not Path(source["path"]).is_absolute()
            or not isinstance(data["library"], str)
            or not Path(data["library"]).is_absolute()
        ):
            raise ValueError
        if (
            type(source["size"]) is not int
            or not 0 <= source["size"] <= MAX_PLAYLIST
            or not isinstance(source["sha256"], str)
            or not re.fullmatch(r"[a-f0-9]{64}", source["sha256"])
        ):
            raise ValueError
        items = data["entries"]
        if type(items) is not list or not 1 <= len(items) <= MAX_ENTRIES:
            raise ValueError
        lines = set()
        for item in items:
            if (
                type(item["line"]) is not int
                or item["line"] < 1
                or item["line"] in lines
                or not isinstance(item["original"], str)
            ):
                raise ValueError
            lines.add(item["line"])
            if item["status"] not in {"matched", "remote", "missing", "ambiguous"}:
                raise ValueError
            if item["status"] == "matched":
                if not relative_path(item["selected"]):
                    raise ValueError
                rec = item["receipt"]
                if (
                    type(rec["size"]) is not int
                    or rec["size"] < 0
                    or not isinstance(rec["sha256"], str)
                    or not re.fullmatch(r"[a-f0-9]{64}", rec["sha256"])
                ):
                    raise ValueError
        return data
    except (ValueError, KeyError, TypeError, RecursionError) as exc:
        raise InputError("invalid schema-1 repair plan") from exc


def apply(data: dict, output: Path) -> dict:
    source = Path(data["source"]["path"])
    library = Path(data["library"])
    if output.suffix.lower() not in {".m3u", ".m3u8"}:
        raise InputError("output must have a .m3u or .m3u8 extension")
    if output.exists() or output.is_symlink():
        raise InputError("output already exists; choose a fresh file")
    if output.resolve() == source.resolve():
        raise InputError("source playlist cannot be overwritten")
    raw, lines, entries = read_playlist(source)
    if (
        len(raw) != data["source"]["size"]
        or hashlib.sha256(raw).hexdigest() != data["source"]["sha256"]
    ):
        raise InputError("source playlist changed; generate a new plan")
    items = {item["line"]: item for item in data["entries"]}
    if (
        len(items) != len(data["entries"])
        or items.keys() != entries.keys()
        or any(items[n]["original"] != original for n, original in entries.items())
    ):
        raise InputError("plan does not account for every original entry exactly once")
    if not library.is_dir() or reparse(library):
        raise InputError("library root is unavailable or is a reparse point")
    verified = {}
    replacements = {}
    for number, original in entries.items():
        item = items[number]
        remote = parts_for(original) is None
        if remote != (item["status"] == "remote"):
            raise InputError("plan changed the local/remote classification")
        if remote:
            continue
        if item["status"] != "matched":
            raise UnresolvedError("local entries remain missing or ambiguous; inspect the plan")
        selected = item["selected"]
        if not relative_path(selected):
            raise InputError("selected target escapes the library")
        target = library
        for part in selected.split("/"):
            target = target / part
            if reparse(target):
                raise InputError("selected path now contains a symlink/reparse point")
        if selected not in verified:
            verified[selected] = receipt(target)
        if verified[selected] != item["receipt"]:
            raise InputError("selected media bytes changed; generate a new plan")
        try:
            reference = Path(os.path.relpath(target, output.parent.resolve())).as_posix()
            if reference.startswith("#"):
                reference = "./" + reference
        except ValueError:  # Different Windows drives cannot have a relative path.
            reference = target.resolve().as_uri()
        if any(ord(c) < 32 for c in reference):
            raise InputError("output reference contains an unsupported control character")
        replacements[number] = reference.encode("utf-8")
    result = bytearray()
    for number, line in enumerate(lines, 1):
        if number in replacements:
            ending = (
                b"\r\n"
                if line.endswith(b"\r\n")
                else line[-1:]
                if line.endswith((b"\r", b"\n"))
                else b""
            )
            bom = b"\xef\xbb\xbf" if number == 1 and raw.startswith(b"\xef\xbb\xbf") else b""
            line = bom + replacements[number] + ending
        result.extend(line)
        if len(result) > MAX_PLAN:
            raise InputError("rendered output exceeds 32 MiB")
    created = False
    try:
        with output.open("xb") as stream:
            created = True
            stream.write(result)
            stream.flush()
            os.fsync(stream.fileno())
    except OSError:
        if created:
            output.unlink(missing_ok=True)
        raise
    return {
        "schema": 1,
        "ok": True,
        "local_entries": len(replacements),
        "remote_entries": len(entries) - len(replacements),
        "unique_files": len(verified),
        "bytes": len(result),
        "sha256": hashlib.sha256(result).hexdigest(),
    }
