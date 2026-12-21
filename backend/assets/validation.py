"""Upload policy: which content types are accepted, per-kind size limits, filename sanitising and
a magic-byte check so a file's bytes match the type it claims."""

import re

from django.conf import settings

# content type -> base kind. SVG/HTML/PDF are deliberately absent (script-capable or unneeded).
ALLOWED_CONTENT_TYPES: dict[str, str] = {
    "image/png": "image",
    "image/jpeg": "image",
    "image/webp": "image",
    "video/mp4": "video",
    "video/quicktime": "video",
    "audio/mpeg": "audio",
    "audio/wav": "audio",
    "audio/x-wav": "audio",
    "audio/wave": "audio",
}
LOGO_COMPATIBLE = {"image"}


class UploadRejected(ValueError):
    pass


def resolve_kind(content_type: str, requested: str | None) -> str:
    base = ALLOWED_CONTENT_TYPES.get(content_type)
    if base is None:
        raise UploadRejected(f"Unsupported file type: {content_type or 'unknown'}.")
    if requested in (None, "", base):
        return base
    if requested == "logo" and base in LOGO_COMPATIBLE:
        return "logo"
    raise UploadRejected(f"A {content_type} file cannot be uploaded as {requested}.")


def check_size(kind: str, size: int) -> None:
    limit = settings.ASSET_MAX_BYTES[kind]
    if size <= 0:
        raise UploadRejected("File is empty.")
    if size > limit:
        limit_mb = limit // (1024 * 1024)
        raise UploadRejected(f"File too large: the limit for {kind} is {limit_mb} MB.")


_UNSAFE = re.compile(r"[^A-Za-z0-9._-]")


def sanitize_filename(name: str) -> str:
    base = re.split(r"[\\/]", name or "")[-1]
    base = _UNSAFE.sub("_", base).lstrip(".")
    return base[-100:] or "file"


def bytes_match_type(content_type: str, head: bytes) -> bool:
    if content_type == "image/png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if content_type == "image/jpeg":
        return head.startswith(b"\xff\xd8\xff")
    if content_type == "image/webp":
        return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    if content_type in ("video/mp4", "video/quicktime"):
        return head[4:8] == b"ftyp"
    if content_type == "audio/mpeg":
        return head.startswith(b"ID3") or head[:2] in (b"\xff\xfb", b"\xff\xf3", b"\xff\xf2")
    if content_type in ("audio/wav", "audio/x-wav", "audio/wave"):
        return head[:4] == b"RIFF" and head[8:12] == b"WAVE"
    return False
