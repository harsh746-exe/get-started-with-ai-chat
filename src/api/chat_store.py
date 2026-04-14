from __future__ import annotations

import json
import os
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ChatStore:
    def __init__(self, db_path: str, upload_dir: str, retention_days: int = 90):
        self._db_path = db_path
        self._upload_dir = Path(upload_dir)
        self._retention_days = retention_days
        self._lock = threading.RLock()

    @property
    def upload_dir(self) -> Path:
        return self._upload_dir

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self._db_path)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON")
        return conn

    def ensure_schema(self) -> None:
        self._upload_dir.mkdir(parents=True, exist_ok=True)
        db_parent = Path(self._db_path).parent
        db_parent.mkdir(parents=True, exist_ok=True)

        with self._lock:
            with self._connect() as conn:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS users (
                        id TEXT PRIMARY KEY,
                        email TEXT NOT NULL,
                        name TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS threads (
                        id TEXT PRIMARY KEY,
                        user_id TEXT NOT NULL,
                        title TEXT NOT NULL,
                        main_context TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL,
                        deleted_at TEXT,
                        FOREIGN KEY(user_id) REFERENCES users(id)
                    );

                    CREATE TABLE IF NOT EXISTS messages (
                        id TEXT PRIMARY KEY,
                        thread_id TEXT NOT NULL,
                        role TEXT NOT NULL,
                        content TEXT NOT NULL,
                        citations_json TEXT,
                        created_at TEXT NOT NULL,
                        FOREIGN KEY(thread_id) REFERENCES threads(id) ON DELETE CASCADE
                    );

                    CREATE TABLE IF NOT EXISTS attachments (
                        id TEXT PRIMARY KEY,
                        thread_id TEXT NOT NULL,
                        user_id TEXT NOT NULL,
                        original_name TEXT NOT NULL,
                        mime_type TEXT NOT NULL,
                        size_bytes INTEGER NOT NULL,
                        storage_path TEXT NOT NULL,
                        status TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        deleted_at TEXT,
                        FOREIGN KEY(thread_id) REFERENCES threads(id) ON DELETE CASCADE,
                        FOREIGN KEY(user_id) REFERENCES users(id)
                    );

                    CREATE TABLE IF NOT EXISTS attachment_chunks (
                        id TEXT PRIMARY KEY,
                        attachment_id TEXT NOT NULL,
                        chunk_index INTEGER NOT NULL,
                        text TEXT NOT NULL,
                        embedding_json TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        FOREIGN KEY(attachment_id) REFERENCES attachments(id) ON DELETE CASCADE
                    );

                    CREATE INDEX IF NOT EXISTS idx_threads_user_updated
                        ON threads(user_id, updated_at DESC);
                    CREATE INDEX IF NOT EXISTS idx_messages_thread_created
                        ON messages(thread_id, created_at ASC);
                    CREATE INDEX IF NOT EXISTS idx_attachments_thread
                        ON attachments(thread_id, created_at ASC);
                    CREATE INDEX IF NOT EXISTS idx_chunks_attachment
                        ON attachment_chunks(attachment_id, chunk_index ASC);
                    """
                )

    def cleanup_retention(self) -> None:
        cutoff = datetime.now(timezone.utc) - timedelta(days=self._retention_days)
        cutoff_iso = cutoff.isoformat()

        with self._lock:
            with self._connect() as conn:
                # Purge soft-deleted attachments older than retention window.
                stale_attachments = conn.execute(
                    """
                    SELECT id, storage_path
                    FROM attachments
                    WHERE deleted_at IS NOT NULL AND deleted_at < ?
                    """,
                    (cutoff_iso,),
                ).fetchall()
                for row in stale_attachments:
                    try:
                        Path(row["storage_path"]).unlink(missing_ok=True)
                    except OSError:
                        pass

                if stale_attachments:
                    attachment_ids = [row["id"] for row in stale_attachments]
                    placeholders = ",".join("?" for _ in attachment_ids)
                    conn.execute(
                        f"DELETE FROM attachment_chunks WHERE attachment_id IN ({placeholders})",
                        attachment_ids,
                    )
                    conn.execute(
                        f"DELETE FROM attachments WHERE id IN ({placeholders})",
                        attachment_ids,
                    )

                # Expire old threads and any explicitly deleted threads past cutoff.
                expirable_threads = conn.execute(
                    """
                    SELECT id FROM threads
                    WHERE updated_at < ? OR (deleted_at IS NOT NULL AND deleted_at < ?)
                    """,
                    (cutoff_iso, cutoff_iso),
                ).fetchall()
                thread_ids = [row["id"] for row in expirable_threads]

                if thread_ids:
                    placeholders = ",".join("?" for _ in thread_ids)
                    attachment_rows = conn.execute(
                        f"""
                        SELECT id, storage_path FROM attachments
                        WHERE thread_id IN ({placeholders})
                        """,
                        thread_ids,
                    ).fetchall()

                    for row in attachment_rows:
                        try:
                            Path(row["storage_path"]).unlink(missing_ok=True)
                        except OSError:
                            pass

                    conn.execute(
                        f"DELETE FROM messages WHERE thread_id IN ({placeholders})",
                        thread_ids,
                    )
                    conn.execute(
                        f"DELETE FROM attachments WHERE thread_id IN ({placeholders})",
                        thread_ids,
                    )
                    conn.execute(
                        f"DELETE FROM threads WHERE id IN ({placeholders})",
                        thread_ids,
                    )

                # Remove orphaned files on disk.
                known_paths = {
                    row["storage_path"]
                    for row in conn.execute(
                        "SELECT storage_path FROM attachments WHERE deleted_at IS NULL"
                    ).fetchall()
                }
                for file_path in self._upload_dir.rglob("*"):
                    if file_path.is_file() and str(file_path) not in known_paths:
                        try:
                            file_path.unlink(missing_ok=True)
                        except OSError:
                            pass

    def upsert_user(self, user_id: str, email: str, name: str) -> dict[str, Any]:
        now = _utc_now()
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO users(id, email, name, created_at)
                    VALUES(?, ?, ?, ?)
                    ON CONFLICT(id) DO UPDATE SET
                        email = excluded.email,
                        name = excluded.name
                    """,
                    (user_id, email, name, now),
                )
        return {"id": user_id, "email": email, "name": name}

    def create_thread(self, user_id: str, title: Optional[str] = None) -> dict[str, Any]:
        thread_id = str(uuid.uuid4())
        now = _utc_now()
        thread_title = (title or "New Chat").strip() or "New Chat"
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO threads(id, user_id, title, main_context, created_at, updated_at)
                    VALUES(?, ?, ?, '', ?, ?)
                    """,
                    (thread_id, user_id, thread_title, now, now),
                )
        return {
            "id": thread_id,
            "user_id": user_id,
            "title": thread_title,
            "main_context": "",
            "created_at": now,
            "updated_at": now,
            "attachment_count": 0,
        }

    def list_threads(self, user_id: str) -> list[dict[str, Any]]:
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT t.id, t.title, t.main_context, t.created_at, t.updated_at,
                        (SELECT COUNT(1) FROM attachments a
                         WHERE a.thread_id = t.id AND a.deleted_at IS NULL) AS attachment_count
                    FROM threads t
                    WHERE t.user_id = ? AND t.deleted_at IS NULL
                    ORDER BY t.updated_at DESC
                    """,
                    (user_id,),
                ).fetchall()
        return [dict(row) for row in rows]

    def get_thread(self, user_id: str, thread_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    """
                    SELECT id, user_id, title, main_context, created_at, updated_at, deleted_at
                    FROM threads
                    WHERE id = ? AND user_id = ? AND deleted_at IS NULL
                    """,
                    (thread_id, user_id),
                ).fetchone()
        return dict(row) if row else None

    def update_thread(
        self,
        user_id: str,
        thread_id: str,
        title: Optional[str] = None,
        main_context: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        now = _utc_now()
        with self._lock:
            with self._connect() as conn:
                existing = conn.execute(
                    """
                    SELECT id, title, main_context
                    FROM threads
                    WHERE id = ? AND user_id = ? AND deleted_at IS NULL
                    """,
                    (thread_id, user_id),
                ).fetchone()
                if not existing:
                    return None

                next_title = title.strip() if title is not None else existing["title"]
                next_title = next_title or "New Chat"
                next_context = main_context if main_context is not None else existing["main_context"]

                conn.execute(
                    """
                    UPDATE threads
                    SET title = ?, main_context = ?, updated_at = ?
                    WHERE id = ? AND user_id = ?
                    """,
                    (next_title, next_context, now, thread_id, user_id),
                )

        return self.get_thread(user_id=user_id, thread_id=thread_id)

    def soft_delete_thread(self, user_id: str, thread_id: str) -> bool:
        now = _utc_now()
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    """
                    UPDATE threads
                    SET deleted_at = ?, updated_at = ?
                    WHERE id = ? AND user_id = ? AND deleted_at IS NULL
                    """,
                    (now, now, thread_id, user_id),
                )
                conn.execute(
                    """
                    UPDATE attachments
                    SET deleted_at = COALESCE(deleted_at, ?)
                    WHERE thread_id = ?
                    """,
                    (now, thread_id),
                )
                return row.rowcount > 0

    def add_message(
        self,
        thread_id: str,
        role: str,
        content: str,
        citations: Optional[list[dict[str, Any]]] = None,
    ) -> dict[str, Any]:
        message_id = str(uuid.uuid4())
        now = _utc_now()
        citations_json = json.dumps(citations or [])
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO messages(id, thread_id, role, content, citations_json, created_at)
                    VALUES(?, ?, ?, ?, ?, ?)
                    """,
                    (message_id, thread_id, role, content, citations_json, now),
                )
                conn.execute(
                    "UPDATE threads SET updated_at = ? WHERE id = ?",
                    (now, thread_id),
                )

        return {
            "id": message_id,
            "thread_id": thread_id,
            "role": role,
            "content": content,
            "annotations": citations or [],
            "created_at": now,
        }

    def list_messages(self, user_id: str, thread_id: str) -> list[dict[str, Any]]:
        with self._lock:
            with self._connect() as conn:
                thread = conn.execute(
                    """
                    SELECT id FROM threads
                    WHERE id = ? AND user_id = ? AND deleted_at IS NULL
                    """,
                    (thread_id, user_id),
                ).fetchone()
                if not thread:
                    return []

                rows = conn.execute(
                    """
                    SELECT id, role, content, citations_json, created_at
                    FROM messages
                    WHERE thread_id = ?
                    ORDER BY created_at ASC
                    """,
                    (thread_id,),
                ).fetchall()

        out: list[dict[str, Any]] = []
        for row in rows:
            annotations: list[dict[str, Any]] = []
            if row["citations_json"]:
                try:
                    annotations = json.loads(row["citations_json"])
                except json.JSONDecodeError:
                    annotations = []
            out.append(
                {
                    "id": row["id"],
                    "role": row["role"],
                    "content": row["content"],
                    "annotations": annotations,
                    "created_at": row["created_at"],
                }
            )
        return out

    def count_active_attachments(self, user_id: str, thread_id: str) -> int:
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    """
                    SELECT COUNT(1) AS cnt
                    FROM attachments
                    WHERE user_id = ? AND thread_id = ? AND deleted_at IS NULL
                    """,
                    (user_id, thread_id),
                ).fetchone()
        return int(row["cnt"] if row else 0)

    def create_attachment(
        self,
        thread_id: str,
        user_id: str,
        original_name: str,
        mime_type: str,
        size_bytes: int,
        storage_path: str,
        status: str,
    ) -> dict[str, Any]:
        attachment_id = str(uuid.uuid4())
        now = _utc_now()
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO attachments(
                        id, thread_id, user_id, original_name, mime_type, size_bytes,
                        storage_path, status, created_at
                    )
                    VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        attachment_id,
                        thread_id,
                        user_id,
                        original_name,
                        mime_type,
                        size_bytes,
                        storage_path,
                        status,
                        now,
                    ),
                )
                conn.execute(
                    "UPDATE threads SET updated_at = ? WHERE id = ?",
                    (now, thread_id),
                )
        return {
            "id": attachment_id,
            "thread_id": thread_id,
            "user_id": user_id,
            "name": original_name,
            "mime_type": mime_type,
            "size_bytes": size_bytes,
            "status": status,
            "created_at": now,
        }

    def update_attachment_status(self, attachment_id: str, status: str) -> None:
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    "UPDATE attachments SET status = ? WHERE id = ?",
                    (status, attachment_id),
                )

    def replace_attachment_chunks(
        self,
        attachment_id: str,
        chunks: list[tuple[int, str, list[float]]],
    ) -> None:
        now = _utc_now()
        with self._lock:
            with self._connect() as conn:
                conn.execute(
                    "DELETE FROM attachment_chunks WHERE attachment_id = ?",
                    (attachment_id,),
                )
                for chunk_index, text, vector in chunks:
                    conn.execute(
                        """
                        INSERT INTO attachment_chunks(
                            id, attachment_id, chunk_index, text, embedding_json, created_at
                        )
                        VALUES(?, ?, ?, ?, ?, ?)
                        """,
                        (
                            str(uuid.uuid4()),
                            attachment_id,
                            chunk_index,
                            text,
                            json.dumps(vector),
                            now,
                        ),
                    )

    def list_attachments(self, user_id: str, thread_id: str) -> list[dict[str, Any]]:
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT id, original_name, mime_type, size_bytes, status, created_at
                    FROM attachments
                    WHERE user_id = ? AND thread_id = ? AND deleted_at IS NULL
                    ORDER BY created_at ASC
                    """,
                    (user_id, thread_id),
                ).fetchall()
        return [
            {
                "id": row["id"],
                "name": row["original_name"],
                "type": row["mime_type"],
                "size": row["size_bytes"],
                "status": row["status"],
                "created_at": row["created_at"],
            }
            for row in rows
        ]

    def get_attachment(self, user_id: str, attachment_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    """
                    SELECT id, thread_id, user_id, original_name, mime_type, size_bytes,
                           storage_path, status, created_at, deleted_at
                    FROM attachments
                    WHERE id = ? AND user_id = ? AND deleted_at IS NULL
                    """,
                    (attachment_id, user_id),
                ).fetchone()
        return dict(row) if row else None

    def delete_attachment(self, user_id: str, attachment_id: str) -> bool:
        now = _utc_now()
        with self._lock:
            with self._connect() as conn:
                row = conn.execute(
                    """
                    SELECT id, thread_id, storage_path
                    FROM attachments
                    WHERE id = ? AND user_id = ? AND deleted_at IS NULL
                    """,
                    (attachment_id, user_id),
                ).fetchone()
                if not row:
                    return False

                conn.execute(
                    """
                    UPDATE attachments
                    SET deleted_at = ?, status = 'deleted'
                    WHERE id = ?
                    """,
                    (now, attachment_id),
                )
                conn.execute(
                    "DELETE FROM attachment_chunks WHERE attachment_id = ?", (attachment_id,))
                conn.execute(
                    "UPDATE threads SET updated_at = ? WHERE id = ?",
                    (now, row["thread_id"]),
                )

                try:
                    Path(row["storage_path"]).unlink(missing_ok=True)
                except OSError:
                    pass

        return True

    def get_thread_chunks(self, user_id: str, thread_id: str) -> list[dict[str, Any]]:
        with self._lock:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT
                        c.id AS chunk_id,
                        c.text AS chunk_text,
                        c.embedding_json,
                        c.chunk_index,
                        a.id AS attachment_id,
                        a.original_name
                    FROM attachment_chunks c
                    JOIN attachments a ON a.id = c.attachment_id
                    JOIN threads t ON t.id = a.thread_id
                    WHERE t.user_id = ?
                      AND t.id = ?
                      AND t.deleted_at IS NULL
                      AND a.deleted_at IS NULL
                      AND a.status = 'processed'
                    """,
                    (user_id, thread_id),
                ).fetchall()

        out: list[dict[str, Any]] = []
        for row in rows:
            try:
                vector = json.loads(row["embedding_json"])
            except json.JSONDecodeError:
                continue
            out.append(
                {
                    "chunk_id": row["chunk_id"],
                    "chunk_text": row["chunk_text"],
                    "chunk_index": row["chunk_index"],
                    "embedding": vector,
                    "attachment_id": row["attachment_id"],
                    "file_name": row["original_name"],
                }
            )
        return out
