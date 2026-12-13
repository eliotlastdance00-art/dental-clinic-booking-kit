"""Checks for files the doctor uploads. The type is decided by the file's first bytes, never by its name."""
from __future__ import annotations

PHOTO_MAX = 2 * 1024 * 1024
VIDEO_MAX = 30 * 1024 * 1024


def photo_type(head: bytes) -> str | None:
    if head.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    return None


def video_type(head: bytes) -> str | None:
    return "mp4" if head[4:8] == b"ftyp" else None


def check(kind: str, data: bytes) -> tuple[str | None, str | None]:
    """(extension, error code). Error codes: file_type, file_size."""
    limit, detect = (PHOTO_MAX, photo_type) if kind == "photo" else (VIDEO_MAX, video_type)
    if len(data) > limit:
        return None, "file_size"
    ext = detect(data[:16])
    return (ext, None) if ext else (None, "file_type")
