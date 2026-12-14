"""A folder, a drawer or a choice as one ZIP (TRANS-4 AC-4, AC-10), streamed: the first bytes leave at once, however
many gigabytes follow (EC-3), and no more than a piece of 1 MB is in memory at any time.

The files go in as they are (stored, not compressed: photos and videos do not get smaller, and the download starts
and runs at the speed of the disk), with ZIP64 where a file or the whole passes 4 GB. The folders keep their
structure, empty ones included; entries whose file is missing are left out (EC-10). Names keep umlauts and emoji
(UTF-8, EC-4).
"""

from __future__ import annotations

import zipfile
from collections.abc import Iterator
from dataclasses import dataclass

from ..models_drawers import FOLDER, Entry
from . import blobs

PIECE = 1024 * 1024
#: Beyond this a member is written with ZIP64 from the start (the stream cannot go back to fix a header).
ZIP64_FROM = 0xFFFFFFFF // 2


@dataclass(frozen=True)
class Member:
    path: str
    entry: Entry


class _Pipe:
    """What ``zipfile`` writes, collected until the generator hands it on. Not seekable: zipfile then writes the
    sizes after each file (data descriptors), as a stream needs."""

    def __init__(self) -> None:
        self.parts: list[bytes] = []
        self.size = 0
        self.position = 0

    def write(self, data: bytes) -> int:
        self.parts.append(bytes(data))
        self.size += len(data)
        self.position += len(data)
        return len(data)

    def tell(self) -> int:
        return self.position

    def flush(self) -> None:
        pass

    def take(self) -> bytes:
        data = b"".join(self.parts)
        self.parts.clear()
        self.size = 0
        return data


def _safe(name: str) -> str:
    # A backslash is a folder to some unpackers on Windows; names never hold a slash (``drawers.clean_name``).
    return name.replace("\\", "_")


def members(rows: list[Entry], roots: list[int]) -> list[Member]:
    """The ZIP's members: ``roots`` and everything below them, each under its path from the root's level."""
    children: dict[int, list[Entry]] = {}
    by_id = {row.id: row for row in rows}
    for row in rows:
        children.setdefault(row.parent_key, []).append(row)
    found: list[Member] = []

    def walk(row: Entry, prefix: str) -> None:
        path = prefix + _safe(row.name)
        if row.kind == FOLDER:
            found.append(Member(path + "/", row))
            for child in sorted(children.get(row.id, []), key=lambda item: item.name_fold):
                walk(child, path + "/")
        elif not row.missing:
            # An empty file has no blob and comes along all the same (TRANS-4).
            found.append(Member(path, row))

    for root_id in roots:
        if root_id in by_id:
            walk(by_id[root_id], "")
    return found


def stream(chosen: list[Member]) -> Iterator[bytes]:
    """The ZIP of ``chosen``, piece by piece. Its files are held until the end (``blobs.hold``): a file deleted
    meanwhile still comes along, a new download no longer finds it (EC-2)."""
    held = blobs.hold(member.entry.blob for member in chosen if member.entry.kind != FOLDER)
    pipe = _Pipe()
    try:
        with zipfile.ZipFile(pipe, "w", zipfile.ZIP_STORED, allowZip64=True) as archive:  # type: ignore[arg-type]
            for member in chosen:
                stamp = member.entry.created_at.timetuple()[:6]
                info = zipfile.ZipInfo(member.path, date_time=max(stamp, (1980, 1, 1, 0, 0, 0)))
                if member.entry.kind == FOLDER:
                    info.external_attr = 0o40755 << 16 | 0x10
                    archive.writestr(info, b"")
                else:
                    info.compress_type = zipfile.ZIP_STORED
                    info.external_attr = 0o644 << 16
                    info.file_size = member.entry.size
                    if not member.entry.blob:
                        archive.writestr(info, b"")
                        continue
                    try:
                        source = open(blobs.path_of(member.entry.blob), "rb")  # noqa: SIM115
                    except OSError:
                        continue
                    with source, archive.open(info, "w", force_zip64=member.entry.size > ZIP64_FROM) as target:
                        while True:
                            data = source.read(PIECE)
                            if not data:
                                break
                            target.write(data)
                            if pipe.size >= PIECE:
                                yield pipe.take()
                if pipe.size >= PIECE:
                    yield pipe.take()
        rest = pipe.take()
        if rest:
            yield rest
    finally:
        blobs.release(held)
