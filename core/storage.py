import hashlib
import mimetypes
from pathlib import Path
from urllib.parse import quote

import gridfs
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured, SuspiciousFileOperation
from django.core.files.base import File
from django.core.files.storage import FileSystemStorage, Storage
from django.db import connection
from django.utils import timezone
from django.utils.deconstruct import deconstructible


def use_gridfs_storage() -> bool:
    """
    Determine whether persistent MongoDB GridFS storage should be used.
    - 'gridfs': always use MongoDB GridFS.
    - 'local': always use local filesystem (development/testing override).
    - 'auto' (default): use GridFS in production (DEBUG=False) and local FS in DEBUG=True.
    """
    backend = getattr(settings, "FILE_STORAGE_BACKEND", "auto").strip().lower()
    if backend == "gridfs":
        return True
    if backend == "local":
        return False
    if backend != "auto":
        raise ImproperlyConfigured(
            "FILE_STORAGE_BACKEND must be one of: 'auto', 'gridfs', or 'local'."
        )
    return not settings.DEBUG


def _normalize_storage_name(name: str) -> str:
    cleaned = (name or "").replace("\\", "/").lstrip("/")
    if not cleaned or ".." in Path(cleaned).parts:
        raise SuspiciousFileOperation(f"Invalid storage path: {name!r}")
    return cleaned


class GridFSFile(File):
    """Django File wrapper around PyMongo GridOut for seekable reads & FileResponse streaming."""

    def __init__(self, grid_out, *, name: str, mode: str = "rb"):
        self._grid_out = grid_out
        self.name = name
        self.mode = mode
        self._closed = False

    @property
    def closed(self) -> bool:
        return self._closed or getattr(self._grid_out, "closed", False)

    @property
    def size(self) -> int:
        return int(getattr(self._grid_out, "length", 0))

    def read(self, num_bytes: int | None = None) -> bytes:
        if num_bytes is None or num_bytes < 0:
            return self._grid_out.read()
        return self._grid_out.read(num_bytes)

    def seek(self, offset: int, whence: int = 0):
        return self._grid_out.seek(offset, whence)

    def tell(self) -> int:
        return self._grid_out.tell()

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def close(self):
        if not self._closed:
            self._grid_out.close()
            self._closed = True


@deconstructible
class MongoGridFSBucketStorage(Storage):
    """Lightweight Django Storage backend backed by PyMongo GridFSBucket."""

    def __init__(self, *, bucket_name: str = "protected_files", allow_public_url: bool = False):
        self.bucket_name = bucket_name
        self.allow_public_url = allow_public_url

    def _bucket(self) -> gridfs.GridFSBucket:
        connection.ensure_connection()
        return gridfs.GridFSBucket(connection.database, bucket_name=self.bucket_name)

    def _find_latest(self, name: str):
        norm = _normalize_storage_name(name)
        cursor = self._bucket().find({"filename": norm}).sort("uploadDate", -1).limit(1)
        return next(cursor, None)

    def get_available_name(self, name, max_length=None):
        norm = _normalize_storage_name(name)
        if not self.exists(norm):
            return norm
        stem = Path(norm).stem
        ext = Path(norm).suffix
        parent = str(Path(norm).parent).replace("\\", "/")
        prefix = "" if parent in {"", "."} else f"{parent}/"
        counter = 1
        while True:
            candidate = f"{prefix}{stem}_{counter}{ext}"
            if not self.exists(candidate):
                if max_length and len(candidate) > max_length:
                    raise SuspiciousFileOperation("Generated filename exceeds max_length.")
                return candidate
            counter += 1

    def _open(self, name: str, mode: str = "rb"):
        if "w" in mode or "+" in mode or "a" in mode:
            raise NotImplementedError("GridFS files are opened read-only via storage.open().")
        norm = _normalize_storage_name(name)
        grid_out = self._find_latest(norm)
        if grid_out is None:
            raise FileNotFoundError(f"GridFS file not found: {norm}")
        return GridFSFile(grid_out, name=norm, mode=mode)

    def _save(self, name: str, content) -> str:
        norm = _normalize_storage_name(name)
        if hasattr(content, "seek"):
            content.seek(0)
        data = content.read()
        if isinstance(data, str):
            data = data.encode("utf-8")

        sha256 = hashlib.sha256(data).hexdigest()
        guessed_type, _ = mimetypes.guess_type(norm)
        content_type = getattr(content, "content_type", None) or guessed_type or "application/octet-stream"
        metadata = {
            "storage_name": norm,
            "sha256": sha256,
            "size_bytes": len(data),
            "content_type": content_type,
            "uploaded_at": timezone.now().isoformat(),
        }
        stream = self._bucket().open_upload_stream(norm, metadata=metadata)
        try:
            stream.write(data)
        finally:
            stream.close()
        return norm

    def exists(self, name: str) -> bool:
        try:
            return self._find_latest(name) is not None
        except SuspiciousFileOperation:
            return False

    def size(self, name: str) -> int:
        grid_out = self._find_latest(name)
        if grid_out is None:
            raise FileNotFoundError(f"GridFS file not found: {name}")
        return int(grid_out.length)

    def get_created_time(self, name: str):
        grid_out = self._find_latest(name)
        if grid_out is None:
            raise FileNotFoundError(f"GridFS file not found: {name}")
        return grid_out.upload_date

    def get_modified_time(self, name: str):
        return self.get_created_time(name)

    def get_metadata(self, name: str) -> dict:
        grid_out = self._find_latest(name)
        if grid_out is None:
            raise FileNotFoundError(f"GridFS file not found: {name}")
        meta = dict(grid_out.metadata or {})
        meta["gridfs_id"] = str(grid_out._id)
        meta["length"] = int(grid_out.length)
        return meta

    def delete(self, name: str):
        if not name:
            return
        try:
            norm = _normalize_storage_name(name)
        except SuspiciousFileOperation:
            return
        bucket = self._bucket()
        for grid_out in list(bucket.find({"filename": norm})):
            bucket.delete(grid_out._id)

    def url(self, name: str) -> str:
        if not self.allow_public_url:
            raise NotImplementedError(
                "Protected files must only be served through authorized application endpoints."
            )
        norm = _normalize_storage_name(name)
        return f"/accounts/org-logo/{quote(norm, safe='/')}"


@deconstructible
class HireLensProtectedStorage(Storage):
    """
    Proxy storage for sensitive candidate/HR files (resumes, joining docs, offer PDFs).
    Routes dynamically to MongoDB GridFS (production/GridFS mode) or PROTECTED_UPLOADS_ROOT (local dev).
    """

    def _delegate(self) -> Storage:
        if use_gridfs_storage():
            return MongoGridFSBucketStorage(bucket_name="protected_files", allow_public_url=False)
        return FileSystemStorage(location=settings.PROTECTED_UPLOADS_ROOT)

    def _open(self, name, mode="rb"):
        return self._delegate().open(name, mode=mode)

    def _save(self, name, content):
        return self._delegate().save(name, content)

    def get_available_name(self, name, max_length=None):
        return self._delegate().get_available_name(name, max_length=max_length)

    def exists(self, name):
        return self._delegate().exists(name)

    def size(self, name):
        return self._delegate().size(name)

    def delete(self, name):
        return self._delegate().delete(name)

    def get_created_time(self, name):
        return self._delegate().get_created_time(name)

    def get_modified_time(self, name):
        return self._delegate().get_modified_time(name)

    def url(self, name):
        raise NotImplementedError(
            "Protected files must only be served through authorized application endpoints."
        )


@deconstructible
class HireLensMediaStorage(Storage):
    """
    Default storage for non-private organization media (logos).
    Uses MongoDB GridFS ('media_files' bucket) in production/GridFS mode or MEDIA_ROOT in local dev.
    """

    def _delegate(self) -> Storage:
        if use_gridfs_storage():
            return MongoGridFSBucketStorage(bucket_name="media_files", allow_public_url=True)
        return FileSystemStorage(location=settings.MEDIA_ROOT, base_url=settings.MEDIA_URL)

    def _open(self, name, mode="rb"):
        return self._delegate().open(name, mode=mode)

    def _save(self, name, content):
        return self._delegate().save(name, content)

    def get_available_name(self, name, max_length=None):
        return self._delegate().get_available_name(name, max_length=max_length)

    def exists(self, name):
        return self._delegate().exists(name)

    def size(self, name):
        return self._delegate().size(name)

    def delete(self, name):
        return self._delegate().delete(name)

    def get_created_time(self, name):
        return self._delegate().get_created_time(name)

    def get_modified_time(self, name):
        return self._delegate().get_modified_time(name)

    def url(self, name):
        if use_gridfs_storage() or not settings.DEBUG:
            norm = _normalize_storage_name(name)
            return f"/accounts/org-logo/{quote(norm, safe='/')}"
        return self._delegate().url(name)
