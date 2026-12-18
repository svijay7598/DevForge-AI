"""Binary storage for uploaded documents.

Kept behind an interface because the local filesystem is a development
convenience: a multi-replica deployment needs S3 or Azure Blob, and the only
thing that should have to change is which implementation is constructed.
"""

from app.storage.base import DocumentStorage, StorageError, StoredFile
from app.storage.factory import get_document_storage, storage_root
from app.storage.local import LocalDocumentStorage

__all__ = [
    "DocumentStorage",
    "LocalDocumentStorage",
    "StorageError",
    "StoredFile",
    "get_document_storage",
    "storage_root",
]
