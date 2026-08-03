"""Upload validation and streaming to disk."""
import os
import tempfile

from fastapi import UploadFile

from .config import MAX_UPLOAD_BYTES, SUPPORTED_SUFFIXES
from .errors import DecimerError, FileTooLarge, InvalidDocument, UnsupportedFile
from .logging_setup import logger

CHUNK_BYTES = 1024 * 1024


def validated_suffix(file: UploadFile) -> str:
    if not file.filename:
        raise UnsupportedFile("no filename provided")
    suffix = os.path.splitext(file.filename)[1].lower()
    if suffix not in SUPPORTED_SUFFIXES:
        raise UnsupportedFile(
            f"unsupported file type '{suffix}'; supported: {sorted(SUPPORTED_SUFFIXES)}"
        )
    return suffix


def save_upload(file: UploadFile, suffix: str) -> str:
    """Stream the body to a temp file, enforcing the size cap as it arrives."""
    tmp = tempfile.NamedTemporaryFile(suffix=suffix, delete=False)
    total = 0
    try:
        while True:
            chunk = file.file.read(CHUNK_BYTES)
            if not chunk:
                break
            total += len(chunk)
            if total > MAX_UPLOAD_BYTES:
                raise FileTooLarge(
                    f"file exceeds the {MAX_UPLOAD_BYTES // (1024 * 1024)} MB limit"
                )
            tmp.write(chunk)
        tmp.close()
    except DecimerError:
        _discard(tmp)
        raise
    except Exception as e:
        _discard(tmp)
        logger.exception("failed to save upload")
        raise DecimerError(f"could not save upload: {e}")

    if total == 0:
        remove(tmp.name)
        raise InvalidDocument("uploaded file is empty")
    return tmp.name


def remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def _discard(tmp) -> None:
    try:
        tmp.close()
    except OSError:
        pass
    remove(tmp.name)
