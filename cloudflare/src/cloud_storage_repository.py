"""Owner-scoped D1 metadata for resumable R2 file uploads."""
from __future__ import annotations

from typing import Any


class D1CloudFileRepository:
    """Persists file metadata and upload state; object bytes remain in private R2."""

    STORAGE_QUOTA_BYTES = 8_000_000_000

    def __init__(self, database: Any) -> None:
        self.db = database

    @staticmethod
    def _changes(result: Any) -> int:
        if isinstance(result, dict):
            return int((result.get("meta") or {}).get("changes", 0))
        meta = getattr(result, "meta", None)
        if meta is not None:
            return int(meta.get("changes", 0))
        return 0

    async def create_upload(self, *, upload_id: str, file_id: str, owner_id: str,
                            object_key: str, file_name: str, content_type: str,
                            size_bytes: int, now: str, expires_at: str) -> bool:
        """Atomically reserve quota before an R2 multipart upload is created."""
        result = await self.db.execute(
            """INSERT INTO cloud_storage_uploads
               (upload_id,file_id,owner_id,object_key,r2_upload_id,file_name,
                content_type,expected_size,status,created_at,updated_at,expires_at)
               SELECT ?,?,?,?,NULL,?,?,?,'creating',?,?,?
               WHERE COALESCE((SELECT SUM(size_bytes) FROM cloud_files WHERE owner_id = ?),0)
                 + COALESCE((SELECT SUM(expected_size) FROM cloud_storage_uploads
                             WHERE owner_id = ? AND status IN ('creating','uploading','completing')
                               AND julianday(expires_at) > julianday(?)),0)
                 + ? <= ?""",
            (upload_id,file_id,owner_id,object_key,file_name,content_type,size_bytes,
             now,now,expires_at,owner_id,owner_id,now,size_bytes,self.STORAGE_QUOTA_BYTES),
        )
        return self._changes(result) == 1

    async def activate_upload(self, upload_id: str, owner_id: str,
                              r2_upload_id: str, now: str) -> bool:
        result = await self.db.execute(
            """UPDATE cloud_storage_uploads SET r2_upload_id = ?, status = 'uploading', updated_at = ?
               WHERE upload_id = ? AND owner_id = ? AND status = 'creating'""",
            (r2_upload_id,now,upload_id,owner_id),
        )
        return self._changes(result) == 1

    async def get_upload(self, upload_id: str, owner_id: str) -> dict[str, Any] | None:
        return await self.db.fetch_one(
            """SELECT upload_id,file_id,owner_id,object_key,r2_upload_id,file_name,
                      content_type,expected_size,status,created_at,updated_at,expires_at
               FROM cloud_storage_uploads WHERE upload_id = ? AND owner_id = ?""",
            (upload_id,owner_id),
        )

    async def record_part(self, upload_id: str, owner_id: str, part_number: int,
                          etag: str, size_bytes: int, now: str) -> bool:
        result = await self.db.execute(
            """INSERT INTO cloud_storage_upload_parts
               (upload_id,part_number,etag,size_bytes,updated_at)
               SELECT ?,?,?,?,? WHERE EXISTS (
                 SELECT 1 FROM cloud_storage_uploads
                 WHERE upload_id = ? AND owner_id = ? AND status = 'uploading'
               )
               ON CONFLICT(upload_id,part_number) DO UPDATE SET
                 etag = excluded.etag, size_bytes = excluded.size_bytes,
                 updated_at = excluded.updated_at""",
            (upload_id,part_number,etag,size_bytes,now,upload_id,owner_id),
        )
        return self._changes(result) == 1

    async def list_parts(self, upload_id: str, owner_id: str) -> list[dict[str, Any]]:
        return await self.db.fetch_all(
            """SELECT p.part_number,p.etag,p.size_bytes
               FROM cloud_storage_upload_parts p
               JOIN cloud_storage_uploads u ON u.upload_id = p.upload_id
               WHERE p.upload_id = ? AND u.owner_id = ?
               ORDER BY p.part_number""",
            (upload_id,owner_id),
        )

    async def begin_completion(self, upload_id: str, owner_id: str, now: str) -> bool:
        result = await self.db.execute(
            """UPDATE cloud_storage_uploads SET status = 'completing', updated_at = ?
               WHERE upload_id = ? AND owner_id = ? AND status = 'uploading'
                 AND julianday(expires_at) > julianday(?)""",
            (now,upload_id,owner_id,now),
        )
        return self._changes(result) == 1

    async def reset_completion(self, upload_id: str, owner_id: str, now: str) -> None:
        await self.db.execute(
            """UPDATE cloud_storage_uploads SET status = 'uploading', updated_at = ?
               WHERE upload_id = ? AND owner_id = ? AND status = 'completing'""",
            (now,upload_id,owner_id),
        )

    async def finish_upload(self, upload_id: str, owner_id: str, etag: str,
                            size_bytes: int, now: str) -> bool:
        """Commit the file row and release the reservation in one D1 batch."""
        results = await self.db.batch([
            ("""INSERT INTO cloud_files
                (file_id,owner_id,object_key,file_name,content_type,size_bytes,etag,created_at,updated_at)
                SELECT file_id,owner_id,object_key,file_name,content_type,?, ?,created_at,?
                FROM cloud_storage_uploads
                WHERE upload_id = ? AND owner_id = ? AND status = 'completing'
                ON CONFLICT(file_id) DO UPDATE SET etag = excluded.etag,
                  size_bytes = excluded.size_bytes, updated_at = excluded.updated_at""",
             (size_bytes,etag,now,upload_id,owner_id)),
            ("""UPDATE cloud_storage_uploads SET status = 'completed', updated_at = ?
               WHERE upload_id = ? AND owner_id = ? AND status = 'completing'""",
             (now,upload_id,owner_id)),
            ("DELETE FROM cloud_storage_upload_parts WHERE upload_id = ?",(upload_id,)),
        ])
        return len(results) >= 2 and self._changes(results[0]) == 1 and self._changes(results[1]) == 1

    async def mark_failed(self, upload_id: str, owner_id: str, now: str) -> None:
        await self.db.execute(
            """UPDATE cloud_storage_uploads SET status = 'failed', updated_at = ?
               WHERE upload_id = ? AND owner_id = ? AND status IN ('creating','uploading')""",
            (now,upload_id,owner_id),
        )

    async def abort_upload(self, upload_id: str, owner_id: str, now: str) -> bool:
        results = await self.db.batch([
            ("""UPDATE cloud_storage_uploads SET status = 'aborted', updated_at = ?
               WHERE upload_id = ? AND owner_id = ? AND status IN ('creating','uploading')""",
             (now,upload_id,owner_id)),
            ("DELETE FROM cloud_storage_upload_parts WHERE upload_id = ?",(upload_id,)),
        ])
        return bool(results and self._changes(results[0]) == 1)

    async def get_file(self, file_id: str, owner_id: str) -> dict[str, Any] | None:
        return await self.db.fetch_one(
            """SELECT file_id,owner_id,object_key,file_name,content_type,size_bytes,etag,created_at,updated_at
               FROM cloud_files WHERE file_id = ? AND owner_id = ?""",
            (file_id,owner_id),
        )

    async def list_files(self, owner_id: str, limit: int = 50, offset: int = 0) -> list[dict[str, Any]]:
        return await self.db.fetch_all(
            """SELECT file_id,file_name,content_type,size_bytes,etag,created_at,updated_at
               FROM cloud_files WHERE owner_id = ?
               ORDER BY created_at DESC LIMIT ? OFFSET ?""",
            (owner_id,limit,offset),
        )

    async def delete_file(self, file_id: str, owner_id: str) -> bool:
        result = await self.db.execute(
            "DELETE FROM cloud_files WHERE file_id = ? AND owner_id = ?",
            (file_id,owner_id),
        )
        return self._changes(result) == 1
