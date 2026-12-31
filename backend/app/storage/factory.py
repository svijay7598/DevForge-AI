"""Construction of the configured storage backend.

A separate module so both the API (through a FastAPI dependency) and the
worker (which has no request scope) build the same thing the same way.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from app.core.config import get_settings
from app.storage.base import DocumentStorage
from app.storage.local import LocalDocumentStorage


def storage_root() -> Path:
    """Where document bytes live on disk.

    Resolved against the repository root rather than the process's working
    directory, so a worker started from a different directory than the API
    does not quietly write to a second location.
    """
    settings = get_settings()
    configured = Path(settings.upload_storage_path).expanduser()
    if configured.is_absolute():
        return configured
    return (Path(__file__).resolve().parents[2] / configured).resolve()


@lru_cache(maxsize=1)
def get_document_storage() -> DocumentStorage:
    root = storage_root()
    root.mkdir(parents=True, exist_ok=True)
    return LocalDocumentStorage(root)
