from __future__ import annotations

import hashlib
import re
import uuid
from pathlib import Path

from fastapi import Response, UploadFile
from interview_data_factory.common import ensure_local_path


MIME_SUFFIXES = {
    "audio/webm": ".webm",
    "audio/ogg": ".ogg",
    "audio/wav": ".wav",
    "audio/x-wav": ".wav",
    "audio/mp4": ".m4a",
    "audio/mpeg": ".mp3",
}
_RANGE = re.compile(r"^bytes=(\d*)-(\d*)$")


class AudioValidationError(ValueError):
    pass


def _signature_matches(mime: str, header: bytes) -> bool:
    if mime == "audio/webm":
        return header.startswith(b"\x1a\x45\xdf\xa3")
    if mime == "audio/ogg":
        return header.startswith(b"OggS")
    if mime in {"audio/wav", "audio/x-wav"}:
        return header.startswith(b"RIFF") and header[8:12] == b"WAVE"
    if mime == "audio/mp4":
        return header[4:8] == b"ftyp"
    if mime == "audio/mpeg":
        return header.startswith(b"ID3") or (len(header) >= 2 and header[0] == 0xFF and header[1] & 0xE0 == 0xE0)
    return False


async def save_upload_to_directory(
    upload: UploadFile,
    destination_dir: Path,
    max_bytes: int,
    basename: str | None = None,
) -> tuple[Path, str, str, int]:
    mime = (upload.content_type or "").split(";", 1)[0].lower()
    if mime not in MIME_SUFFIXES:
        raise AudioValidationError("unsupported_audio_type")
    destination_dir.mkdir(parents=True, exist_ok=True)
    temporary = destination_dir / f".{uuid.uuid4().hex}.upload"
    digest = hashlib.sha256()
    size = 0
    header = b""
    try:
        with temporary.open("xb") as handle:
            while chunk := await upload.read(1024 * 1024):
                size += len(chunk)
                if size > max_bytes:
                    raise AudioValidationError("audio_too_large")
                if not header:
                    header = chunk[:16]
                digest.update(chunk)
                handle.write(chunk)
        if size < 16 or not _signature_matches(mime, header):
            raise AudioValidationError("invalid_audio_signature")
        final = ensure_local_path(
            destination_dir,
            destination_dir / f"{basename or uuid.uuid4().hex}{MIME_SUFFIXES[mime]}",
        )
        if final.exists():
            raise AudioValidationError("audio_already_attached")
        temporary.replace(final)
    finally:
        await upload.close()
        temporary.unlink(missing_ok=True)
    return final, mime, digest.hexdigest(), size


async def save_audio_upload(
    upload: UploadFile,
    attempt_id: str,
    runtime_dir: Path,
    max_bytes: int,
) -> tuple[str, str, str, int]:
    final, mime, digest, size = await save_upload_to_directory(
        upload, runtime_dir / "audio", max_bytes, basename=f"{attempt_id}-{uuid.uuid4().hex}"
    )
    return final.relative_to(runtime_dir.resolve()).as_posix(), mime, digest, size


def audio_file_response(runtime_dir: Path, relative_path: str, mime: str, range_header: str | None) -> Response:
    path = ensure_local_path(runtime_dir, relative_path)
    if not path.is_file():
        raise AudioValidationError("audio_not_found")
    size = path.stat().st_size
    start, end = 0, size - 1
    partial = False
    if range_header:
        match = _RANGE.match(range_header)
        if not match:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        first, last = match.groups()
        if not first and not last:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        if first:
            start = int(first)
            end = min(int(last), size - 1) if last else size - 1
        else:
            suffix = int(last)
            if suffix <= 0:
                return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
            start = max(0, size - suffix)
        if start >= size or end < start:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{size}"})
        partial = True
    length = end - start + 1
    with path.open("rb") as handle:
        handle.seek(start)
        content = handle.read(length)
    headers = {
        "Accept-Ranges": "bytes",
        "Content-Length": str(length),
    }
    if partial:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"
    return Response(
        content=content,
        status_code=206 if partial else 200,
        media_type=mime,
        headers=headers,
    )
