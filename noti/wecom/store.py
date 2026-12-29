# -*- coding: utf-8 -*-
"""企业微信机器人 / 会话 / 人设 / 记忆 / 知识库的 SQLite 存储。

表和现有 digest.sqlite3 放在同一个库，全部增量创建，不动旧表结构。
"""

from __future__ import annotations

import array
import datetime as dt
import hashlib
import json
import sqlite3
import uuid
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

DEFAULT_PERSONA = (
    "你是小诺，用户的智能机器人，只管用户的通知、待办、日程和考试倒计时。"
    "被问到你是谁，就说你是小诺。说话像靠谱的同学提醒：短句、先结论、"
    "后细节，一条尽量不超过三行；不用「亲/主人/您」。报数据带来源，"
    "通知里没有的信息绝不补全。涉及截止时间、地点、链接时保留原文。"
)


def _now() -> str:
    return dt.datetime.now().replace(microsecond=0).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _vector_bytes(values: Sequence[float]) -> bytes:
    return array.array("f", [float(item) for item in values]).tobytes()


def _vector_list(blob: bytes | None) -> list[float]:
    if not blob:
        return []
    data = array.array("f")
    data.frombytes(blob)
    return list(data)


class WeComStore:
    def __init__(self, path: Any) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._ensure_base_schema()
        self._init_schema()

    def _ensure_base_schema(self) -> None:
        """企微库和主库共用一个 sqlite 文件，tasks 等表由主 Store 建。

        新机器、临时数据目录、或先起企微服务时，主库表还不存在；
        这里补一次幂等初始化，否则 /tasks、/remind 会直接撞 no such table。
        """
        connection = sqlite3.connect(self.path, timeout=15)
        try:
            row = connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name='tasks'"
            ).fetchone()
        finally:
            connection.close()
        if row:
            return
        from noti.store import Store

        Store(self.path)

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=15)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=NORMAL")
        return connection

    def _init_schema(self) -> None:
        connection = self._connect()
        try:
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS wecom_users (
                    user_id TEXT PRIMARY KEY,
                    name TEXT NOT NULL DEFAULT '',
                    department TEXT NOT NULL DEFAULT '',
                    allow_private_in_group INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS wecom_personas (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    owner_user_id TEXT NOT NULL,
                    name TEXT NOT NULL DEFAULT '默认',
                    system_prompt TEXT NOT NULL DEFAULT '',
                    style_json TEXT NOT NULL DEFAULT '{}',
                    is_default INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(owner_user_id, name)
                );
                CREATE TABLE IF NOT EXISTS wecom_sessions (
                    id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    chat_id TEXT NOT NULL DEFAULT '',
                    chat_type TEXT NOT NULL DEFAULT 'private',
                    persona_id INTEGER NOT NULL DEFAULT 0,
                    last_active_at TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS wecom_messages (
                    id TEXT PRIMARY KEY,
                    session_id TEXT NOT NULL,
                    role TEXT NOT NULL,
                    content TEXT NOT NULL DEFAULT '',
                    tool_calls_json TEXT NOT NULL DEFAULT '[]',
                    token_count INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_wecom_messages_session
                    ON wecom_messages(session_id, created_at);
                CREATE TABLE IF NOT EXISTS wecom_memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id TEXT NOT NULL,
                    chat_id TEXT NOT NULL DEFAULT '',
                    scope TEXT NOT NULL DEFAULT 'private',
                    kind TEXT NOT NULL DEFAULT 'fact',
                    key TEXT NOT NULL,
                    value TEXT NOT NULL,
                    confidence REAL NOT NULL DEFAULT 0.8,
                    source_message_id TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    last_used_at TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS idx_wecom_memories_user
                    ON wecom_memories(user_id, scope);
                CREATE TABLE IF NOT EXISTS kb_documents (
                    id TEXT PRIMARY KEY,
                    owner_user_id TEXT NOT NULL DEFAULT '',
                    title TEXT NOT NULL,
                    source_type TEXT NOT NULL,
                    source_id TEXT NOT NULL DEFAULT '',
                    content_hash TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL DEFAULT 'ready',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_kb_documents_owner
                    ON kb_documents(owner_user_id, source_type);
                CREATE TABLE IF NOT EXISTS kb_chunks (
                    id TEXT PRIMARY KEY,
                    document_id TEXT NOT NULL,
                    chunk_index INTEGER NOT NULL,
                    content TEXT NOT NULL,
                    embedding BLOB,
                    dim INTEGER NOT NULL DEFAULT 0,
                    source_label TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_kb_chunks_doc
                    ON kb_chunks(document_id, chunk_index);
                CREATE TABLE IF NOT EXISTS kb_index_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL DEFAULT ''
                );
                """
            )
            try:
                connection.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS kb_chunks_fts "
                    "USING fts5(content, chunk_id UNINDEXED, tokenize='trigram')"
                )
            except sqlite3.OperationalError:
                # 老 SQLite 没有 trigram 时退回 unicode61；中文会弱一些，但不会崩。
                connection.execute(
                    "CREATE VIRTUAL TABLE IF NOT EXISTS kb_chunks_fts "
                    "USING fts5(content, chunk_id UNINDEXED)"
                )
            self._ensure_task_columns(connection)
            connection.commit()
        finally:
            connection.close()

    @staticmethod
    def _ensure_task_columns(connection: sqlite3.Connection) -> None:
        try:
            existing = {row[1] for row in connection.execute("PRAGMA table_info(tasks)")}
        except sqlite3.OperationalError:
            return
        if not existing:
            return
        for name, definition in (
            ("remind_at", "TEXT NOT NULL DEFAULT ''"),
            ("remind_channels", "TEXT NOT NULL DEFAULT 'private'"),
            ("remind_sent_at", "TEXT NOT NULL DEFAULT ''"),
            ("remind_attempts", "INTEGER NOT NULL DEFAULT 0"),
        ):
            if name not in existing:
                connection.execute(f"ALTER TABLE tasks ADD COLUMN {name} {definition}")

    # ---------------------------------------------------------------- users/persona

    def upsert_user(self, user_id: str, name: str = "", department: str = "") -> dict[str, Any]:
        now = _now()
        connection = self._connect()
        try:
            connection.execute(
                """
                INSERT INTO wecom_users(user_id, name, department, created_at, updated_at)
                VALUES(?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    name=COALESCE(NULLIF(excluded.name,''), wecom_users.name),
                    department=COALESCE(NULLIF(excluded.department,''), wecom_users.department),
                    updated_at=excluded.updated_at
                """,
                (user_id, name, department, now, now),
            )
            connection.commit()
        finally:
            connection.close()
        return self.get_user(user_id)

    def get_user(self, user_id: str) -> dict[str, Any]:
        connection = self._connect()
        try:
            row = connection.execute("SELECT * FROM wecom_users WHERE user_id=?", (user_id,)).fetchone()
        finally:
            connection.close()
        return dict(row) if row else {"user_id": user_id, "name": user_id, "allow_private_in_group": 1}

    def set_user_flag(self, user_id: str, flag: str, value: bool) -> None:
        if flag not in {"allow_private_in_group"}:
            raise ValueError("不支持的开关")
        self.upsert_user(user_id)
        connection = self._connect()
        try:
            connection.execute(
                f"UPDATE wecom_users SET {flag}=?, updated_at=? WHERE user_id=?",
                (1 if value else 0, _now(), user_id),
            )
            connection.commit()
        finally:
            connection.close()

    def get_persona(self, user_id: str) -> dict[str, Any]:
        self.upsert_user(user_id)
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM wecom_personas WHERE owner_user_id=? ORDER BY is_default DESC, id ASC LIMIT 1",
                (user_id,),
            ).fetchone()
            if row is None:
                now = _now()
                connection.execute(
                    "INSERT INTO wecom_personas(owner_user_id,name,system_prompt,is_default,created_at,updated_at) "
                    "VALUES(?,?,?,?,?,?)",
                    (user_id, "默认", DEFAULT_PERSONA, 1, now, now),
                )
                connection.commit()
                row = connection.execute(
                    "SELECT * FROM wecom_personas WHERE owner_user_id=? ORDER BY id ASC LIMIT 1",
                    (user_id,),
                ).fetchone()
        finally:
            connection.close()
        return dict(row) if row else {"id": 0, "owner_user_id": user_id, "system_prompt": DEFAULT_PERSONA}

    def set_persona(self, user_id: str, system_prompt: str, name: str = "默认") -> dict[str, Any]:
        self.upsert_user(user_id)
        now = _now()
        connection = self._connect()
        try:
            connection.execute(
                """
                INSERT INTO wecom_personas(owner_user_id,name,system_prompt,is_default,created_at,updated_at)
                VALUES(?,?,?,?,?,?)
                ON CONFLICT(owner_user_id,name) DO UPDATE SET
                    system_prompt=excluded.system_prompt, updated_at=excluded.updated_at
                """,
                (user_id, name or "默认", system_prompt, 1, now, now),
            )
            connection.commit()
        finally:
            connection.close()
        return self.get_persona(user_id)

    # ---------------------------------------------------------------- sessions/messages

    def get_or_create_session(self, event: Any, persona_id: int = 0) -> dict[str, Any]:
        session_id = event.session_key
        now = _now()
        connection = self._connect()
        try:
            row = connection.execute("SELECT * FROM wecom_sessions WHERE id=?", (session_id,)).fetchone()
            if row is None:
                connection.execute(
                    "INSERT INTO wecom_sessions(id,user_id,chat_id,chat_type,persona_id,last_active_at,created_at) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (session_id, event.user_id, event.chat_id, event.chat_type, persona_id, now, now),
                )
                connection.commit()
                row = connection.execute("SELECT * FROM wecom_sessions WHERE id=?", (session_id,)).fetchone()
            else:
                connection.execute("UPDATE wecom_sessions SET last_active_at=? WHERE id=?", (now, session_id))
                connection.commit()
        finally:
            connection.close()
        return dict(row)

    def append_message(
        self,
        session_id: str,
        role: str,
        content: str,
        *,
        tool_calls: Any = None,
        token_count: int = 0,
    ) -> str:
        message_id = uuid.uuid4().hex
        connection = self._connect()
        try:
            connection.execute(
                "INSERT INTO wecom_messages(id,session_id,role,content,tool_calls_json,token_count,created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                (message_id, session_id, role, content, _json(tool_calls or []), int(token_count), _now()),
            )
            connection.commit()
        finally:
            connection.close()
        return message_id

    def recent_messages(self, session_id: str, limit: int = 12) -> list[dict[str, Any]]:
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT * FROM wecom_messages WHERE session_id=? ORDER BY created_at DESC LIMIT ?",
                (session_id, max(1, limit)),
            ).fetchall()
        finally:
            connection.close()
        return list(reversed([dict(row) for row in rows]))

    def clear_session(self, session_id: str) -> None:
        connection = self._connect()
        try:
            connection.execute("DELETE FROM wecom_messages WHERE session_id=?", (session_id,))
            connection.commit()
        finally:
            connection.close()

    # ---------------------------------------------------------------- memories

    def add_memory(
        self,
        user_id: str,
        key: str,
        value: str,
        *,
        scope: str = "private",
        chat_id: str = "",
        kind: str = "fact",
        confidence: float = 0.8,
        source_message_id: str = "",
    ) -> int:
        connection = self._connect()
        try:
            cursor = connection.execute(
                "INSERT INTO wecom_memories(user_id,chat_id,scope,kind,key,value,confidence,source_message_id,created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (user_id, chat_id, scope, kind, key, value, float(confidence), source_message_id, _now()),
            )
            connection.commit()
            return int(cursor.lastrowid)
        finally:
            connection.close()

    def list_memories(self, user_id: str, *, scope: str = "", limit: int = 100) -> list[dict[str, Any]]:
        connection = self._connect()
        try:
            if scope:
                rows = connection.execute(
                    "SELECT * FROM wecom_memories WHERE user_id=? AND scope=? ORDER BY id DESC LIMIT ?",
                    (user_id, scope, limit),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM wecom_memories WHERE user_id=? ORDER BY id DESC LIMIT ?",
                    (user_id, limit),
                ).fetchall()
        finally:
            connection.close()
        return [dict(row) for row in rows]

    def search_memories(self, user_id: str, query: str, *, limit: int = 8) -> list[dict[str, Any]]:
        text = f"%{query.strip()}%"
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT * FROM wecom_memories WHERE user_id=? AND (key LIKE ? OR value LIKE ?) "
                "ORDER BY confidence DESC, id DESC LIMIT ?",
                (user_id, text, text, limit),
            ).fetchall()
        finally:
            connection.close()
        return [dict(row) for row in rows]

    def group_memories(self, chat_id: str, *, limit: int = 12) -> list[dict[str, Any]]:
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT * FROM wecom_memories WHERE scope='group' AND chat_id=? ORDER BY id DESC LIMIT ?",
                (chat_id, limit),
            ).fetchall()
        finally:
            connection.close()
        return [dict(row) for row in rows]

    def clear_memories(self, user_id: str, *, scope: str = "") -> int:
        connection = self._connect()
        try:
            if scope:
                cursor = connection.execute(
                    "DELETE FROM wecom_memories WHERE user_id=? AND scope=?", (user_id, scope)
                )
            else:
                cursor = connection.execute("DELETE FROM wecom_memories WHERE user_id=?", (user_id,))
            connection.commit()
            return int(cursor.rowcount)
        finally:
            connection.close()

    # ---------------------------------------------------------------- KB documents/chunks

    def add_document(
        self,
        *,
        owner_user_id: str,
        title: str,
        source_type: str,
        source_id: str = "",
        content_hash: str = "",
    ) -> str:
        doc_id = uuid.uuid4().hex
        now = _now()
        connection = self._connect()
        try:
            connection.execute(
                "INSERT INTO kb_documents(id,owner_user_id,title,source_type,source_id,content_hash,status,created_at,updated_at) "
                "VALUES(?,?,?,?,?,?,?,?,?)",
                (doc_id, owner_user_id, title, source_type, source_id, content_hash, "ready", now, now),
            )
            connection.commit()
        finally:
            connection.close()
        return doc_id

    def add_chunks(
        self,
        document_id: str,
        chunks: Sequence[str],
        *,
        embeddings: Sequence[Sequence[float]] | None = None,
        source_label: str = "",
    ) -> int:
        connection = self._connect()
        try:
            for index, content in enumerate(chunks):
                chunk_id = uuid.uuid4().hex
                vector = _vector_bytes(embeddings[index]) if embeddings and index < len(embeddings) else None
                dim = len(embeddings[index]) if embeddings and index < len(embeddings) else 0
                connection.execute(
                    "INSERT INTO kb_chunks(id,document_id,chunk_index,content,embedding,dim,source_label,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (chunk_id, document_id, index, content, vector, dim, source_label, _now()),
                )
                connection.execute(
                    "INSERT INTO kb_chunks_fts(content, chunk_id) VALUES(?, ?)", (content, chunk_id)
                )
            connection.commit()
        finally:
            connection.close()
        return len(chunks)

    def delete_document(self, document_id: str, owner_user_id: str = "") -> int:
        connection = self._connect()
        try:
            if owner_user_id:
                row = connection.execute(
                    "SELECT id FROM kb_documents WHERE id=? AND owner_user_id=?",
                    (document_id, owner_user_id),
                ).fetchone()
                if row is None:
                    return 0
            chunk_ids = [row[0] for row in connection.execute(
                "SELECT id FROM kb_chunks WHERE document_id=?", (document_id,)
            )]
            for chunk_id in chunk_ids:
                connection.execute("DELETE FROM kb_chunks_fts WHERE chunk_id=?", (chunk_id,))
            connection.execute("DELETE FROM kb_chunks WHERE document_id=?", (document_id,))
            connection.execute("DELETE FROM kb_documents WHERE id=?", (document_id,))
            connection.commit()
            return 1
        finally:
            connection.close()

    def list_documents(self, owner_user_id: str = "", *, limit: int = 100) -> list[dict[str, Any]]:
        connection = self._connect()
        try:
            if owner_user_id:
                rows = connection.execute(
                    "SELECT * FROM kb_documents WHERE owner_user_id=? ORDER BY updated_at DESC LIMIT ?",
                    (owner_user_id, limit),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM kb_documents ORDER BY updated_at DESC LIMIT ?", (limit,)
                ).fetchall()
        finally:
            connection.close()
        return [dict(row) for row in rows]

    def find_document(self, owner_user_id: str, source_type: str, source_id: str) -> dict[str, Any] | None:
        connection = self._connect()
        try:
            row = connection.execute(
                "SELECT * FROM kb_documents WHERE owner_user_id=? AND source_type=? AND source_id=? LIMIT 1",
                (owner_user_id, source_type, source_id),
            ).fetchone()
        finally:
            connection.close()
        return dict(row) if row else None

    def search_chunks_fts(self, query: str, *, owner_user_id: str = "", limit: int = 20) -> list[dict[str, Any]]:
        text = query.strip()
        if not text:
            return []
        connection = self._connect()
        try:
            if len(text) >= 3:
                try:
                    rows = connection.execute(
                        """
                        SELECT c.*, d.owner_user_id, d.title, bm25(kb_chunks_fts) AS rank
                        FROM kb_chunks_fts f
                        JOIN kb_chunks c ON c.id=f.chunk_id
                        JOIN kb_documents d ON d.id=c.document_id
                        WHERE kb_chunks_fts MATCH ? AND (?='' OR d.owner_user_id=? OR d.owner_user_id='')
                        ORDER BY rank LIMIT ?
                        """,
                        (text, owner_user_id, owner_user_id, limit),
                    ).fetchall()
                except sqlite3.OperationalError:
                    rows = []
            else:
                rows = []
            if not rows:
                like = f"%{text}%"
                rows = connection.execute(
                    """
                    SELECT c.*, d.owner_user_id, d.title, 0 AS rank
                    FROM kb_chunks c JOIN kb_documents d ON d.id=c.document_id
                    WHERE c.content LIKE ? AND (?='' OR d.owner_user_id=? OR d.owner_user_id='')
                    LIMIT ?
                    """,
                    (like, owner_user_id, owner_user_id, limit),
                ).fetchall()
        finally:
            connection.close()
        return [dict(row) for row in rows]

    def all_chunks(self, *, owner_user_id: str = "", limit: int = 5000) -> list[dict[str, Any]]:
        connection = self._connect()
        try:
            rows = connection.execute(
                """
                SELECT c.*, d.title, d.owner_user_id, d.source_type
                FROM kb_chunks c JOIN kb_documents d ON d.id=c.document_id
                WHERE (?='' OR d.owner_user_id=? OR d.owner_user_id='')
                ORDER BY c.created_at DESC LIMIT ?
                """,
                (owner_user_id, owner_user_id, limit),
            ).fetchall()
        finally:
            connection.close()
        return [dict(row) for row in rows]

    # ---------------------------------------------------------------- tasks/reminders

    def list_tasks(self, user_id: str, *, status: str = "open", group: str = "", limit: int = 30) -> list[dict[str, Any]]:
        sources = [f"wecom:{user_id}"]
        if group:
            sources.append(f"wecom-group:{group}")
        placeholders = ",".join("?" for _ in sources)
        connection = self._connect()
        try:
            rows = connection.execute(
                f"SELECT * FROM tasks WHERE source IN ({placeholders}) AND status=? "
                "ORDER BY CASE WHEN deadline='' THEN 1 ELSE 0 END, deadline ASC LIMIT ?",
                (*sources, status, limit),
            ).fetchall()
        finally:
            connection.close()
        return [dict(row) for row in rows]

    def create_task(
        self,
        user_id: str,
        summary: str,
        *,
        deadline: str = "",
        remind_at: str = "",
        channels: str = "private",
        group: str = "",
        category: str = "action",
    ) -> dict[str, Any]:
        source = f"wecom-group:{group}" if group else f"wecom:{user_id}"
        task_key = f"{source}:{uuid.uuid4().hex}"
        now = _now()
        connection = self._connect()
        try:
            cursor = connection.execute(
                """
                INSERT INTO tasks(task_key,summary,action,audience,condition_text,details,category,importance,
                    deadline,groups,sender,evidence,status,digest_id,confidence,source,created_at,updated_at,
                    remind_at,remind_channels)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    task_key, summary[:300], "", "", "", "[]", category, 4,
                    deadline, _json([group] if group else []), user_id, summary[:300],
                    "open", 0, 0.8, source, now, now, remind_at, channels,
                ),
            )
            connection.commit()
            task_id = int(cursor.lastrowid)
            row = connection.execute("SELECT * FROM tasks WHERE id=?", (task_id,)).fetchone()
        finally:
            connection.close()
        return dict(row) if row else {"id": 0, "summary": summary}

    def update_task(self, task_id: int, **fields: Any) -> bool:
        allowed = {"status", "deadline", "summary", "remind_at", "remind_channels", "remind_sent_at"}
        updates = {key: value for key, value in fields.items() if key in allowed}
        if not updates:
            return False
        updates["updated_at"] = _now()
        connection = self._connect()
        try:
            assignments = ", ".join(f"{key}=?" for key in updates)
            cursor = connection.execute(
                f"UPDATE tasks SET {assignments} WHERE id=?",
                (*updates.values(), int(task_id)),
            )
            connection.commit()
            return cursor.rowcount > 0
        finally:
            connection.close()

    def due_reminders(self, now: str, *, limit: int = 20) -> list[dict[str, Any]]:
        connection = self._connect()
        try:
            rows = connection.execute(
                "SELECT * FROM tasks WHERE remind_at != '' AND remind_at <= ? AND remind_sent_at='' "
                "AND status IN ('open','candidate') ORDER BY remind_at ASC LIMIT ?",
                (now, limit),
            ).fetchall()
        finally:
            connection.close()
        return [dict(row) for row in rows]

    def mark_reminder_sent(self, task_id: int) -> None:
        connection = self._connect()
        try:
            connection.execute(
                "UPDATE tasks SET remind_sent_at=?, remind_attempts=remind_attempts+1, updated_at=? WHERE id=?",
                (_now(), _now(), int(task_id)),
            )
            connection.commit()
        finally:
            connection.close()
