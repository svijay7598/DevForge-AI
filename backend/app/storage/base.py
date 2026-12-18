"""Storage interface and the record of a stored object."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Protocol


@dataclass(frozen=True, slots=True)
class StoredFile:
    """What a completed upload produced.

    ``key`` is opaque to callers — it is the storage backend's own handle,
    never a path the client supplied and never something to join onto a
    filesystem root by hand.
    """

    key: str
    size_bytes: int
    #: SHA-256 of the content. Used to detect a re-upload of identical bytes
    #: and to prove at read time that nothing changed underneath us.
    checksum: str


class StorageError(RuntimeError):
    """Raised when the backend cannot satisfy a request."""


class DocumentStorage(Protocol):
    """Where document bytes live.

    Implementations must treat every input as hostile: a caller-supplied
    filename never determines the stored location.
    """

    async def save(
        self,
        *,
        organization_id: uuid.UUID,
        project_id: uuid.UUID,
        content: AsyncIterator[bytes],
        max_bytes: int,
    ) -> StoredFile:
        """Stream ``content`` to storage, stopping if it exceeds ``max_bytes``."""
        ...

    async def open(self, key: str) -> AsyncIterator[bytes]: ...

    async def read(self, key: str) -> bytes: ...

    async def delete(self, key: str) -> None: ...
