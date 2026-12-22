# -*- coding: utf-8 -*-
"""轻量知识库：文档解析、递归切块、本地嵌入、FTS5 + 向量混合检索。"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import threading
from pathlib import Path
from typing import Any, Iterable, Sequence

from noticehub.wecom.store import WeComStore, _vector_list

LOGGER = logging.getLogger(__name__)

DEFAULT_EMBED_MODEL = "BAAI/bge-small-zh-v1.5"


def chunk_text(text: str, size: int = 512, overlap: int = 50) -> list[str]:
    body = re.sub(r"\r\n?", "\n", str(text or "")).strip()
    if not body:
        return []
    paragraphs = [part.strip() for part in re.split(r"\n{2,}", body) if part.strip()]
    chunks: list[str] = []
    current = ""
    for paragraph in paragraphs:
        if len(current) + len(paragraph) + 1 <= size:
            current = f"{current}\n{paragraph}".strip()
            continue
        if current:
            chunks.append(current)
        if len(paragraph) <= size:
            current = paragraph
            continue
        start = 0
        while start < len(paragraph):
            end = min(len(paragraph), start + size)
            piece = paragraph[start:end].strip()
            if piece:
                chunks.append(piece)
            if end >= len(paragraph):
                break
            start = max(end - overlap, start + 1)
        current = ""
    if current:
        chunks.append(current)
    return chunks


def parse_document(path: Path) -> str:
    suffix = path.suffix.lower()
    if suffix in {".txt", ".md", ".markdown", ".rst"}:
        return path.read_text(encoding="utf-8", errors="replace")
    if suffix == ".pdf":
        from pypdf import PdfReader

        reader = PdfReader(str(path))
        return "\n".join(page.extract_text() or "" for page in reader.pages)
    if suffix == ".docx":
        from docx import Document

        document = Document(str(path))
        return "\n".join(paragraph.text for paragraph in document.paragraphs)
    if suffix in {".xlsx", ".xls"}:
        from openpyxl import load_workbook

        workbook = load_workbook(str(path), read_only=True, data_only=True)
        lines: list[str] = []
        for sheet in workbook.worksheets:
            lines.append(f"# Sheet: {sheet.title}")
            for row in sheet.iter_rows(values_only=True):
                values = [str(cell) for cell in row if cell is not None]
                if values:
                    lines.append("\t".join(values))
        return "\n".join(lines)
    raise ValueError(f"不支持的文档类型：{suffix}")


class LocalEmbedder:
    """fastembed 懒加载；没安装/下载失败就返回 None，检索自动退回 FTS。

    首次加载可能要下载 ~90MB 模型。业务线程（企微回调）不能等它，
    所以服务启动时用后台线程 warmup() 占住加载；加载期间 available
    直接返回 False，检索走 FTS，不会把 5 秒回调超时耗在下载上。
    """

    def __init__(self, model_name: str = DEFAULT_EMBED_MODEL, cache_dir: str | Path | None = None) -> None:
        self.model_name = model_name
        # 不给 cache_dir 时 fastembed 会落到系统临时目录，重启/清理后模型要重下；
        # 统一放 data/models，便于手动放置和迁移。
        self.cache_dir = str(cache_dir) if cache_dir else ""
        self._model: Any = None
        self._failed = ""
        self._loading = False
        self._lock = threading.Lock()

    @property
    def loading(self) -> bool:
        return self._loading

    def warmup(self) -> bool:
        """阻塞加载模型，只应在后台线程里调用。"""
        return self._ensure_loaded()

    def _ensure_loaded(self) -> bool:
        if self._model is not None:
            return True
        if self._failed:
            return False
        with self._lock:
            if self._model is not None:
                return True
            if self._failed or self._loading:
                return False
            self._loading = True
        try:
            from fastembed import TextEmbedding

            if self.cache_dir:
                Path(self.cache_dir).mkdir(parents=True, exist_ok=True)
            self._model = TextEmbedding(
                model_name=self.model_name,
                cache_dir=self.cache_dir or None,
            )
            return True
        except Exception as error:  # noqa: BLE001 - 缺少模型/依赖时降级
            self._failed = str(error)[:200]
            LOGGER.warning("本地嵌入不可用，降级 FTS：%s", self._failed)
            return False
        finally:
            with self._lock:
                self._loading = False

    @property
    def available(self) -> bool:
        if self._model is not None:
            return True
        if self._failed or self._loading:
            return False
        return self._ensure_loaded()

    @property
    def error(self) -> str:
        return self._failed

    def embed(self, texts: Sequence[str]) -> list[list[float]] | None:
        if not self.available:
            return None
        try:
            return [list(map(float, vector)) for vector in self._model.embed(list(texts))]
        except Exception as error:  # noqa: BLE001
            self._failed = str(error)[:200]
            LOGGER.warning("嵌入失败，降级 FTS：%s", self._failed)
            return None


class KnowledgeBase:
    def __init__(self, store: WeComStore, embedder: LocalEmbedder | None = None) -> None:
        self.store = store
        self.embedder = embedder or LocalEmbedder()

    def add_text(
        self,
        owner_user_id: str,
        title: str,
        text: str,
        *,
        source_type: str = "upload",
        source_id: str = "",
        source_label: str = "",
    ) -> dict[str, Any]:
        digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
        existing = self.store.find_document(owner_user_id, source_type, source_id) if source_id else None
        if existing and existing.get("content_hash") == digest:
            return {"id": existing["id"], "title": existing["title"], "chunks": 0, "embedded": True, "skipped": True}
        if existing:
            self.store.delete_document(existing["id"], owner_user_id)
        doc_id = self.store.add_document(
            owner_user_id=owner_user_id,
            title=title,
            source_type=source_type,
            source_id=source_id,
            content_hash=digest,
        )
        chunks = chunk_text(text)
        embeddings = self.embedder.embed(chunks) if chunks else None
        count = self.store.add_chunks(doc_id, chunks, embeddings=embeddings, source_label=source_label or title)
        return {"id": doc_id, "title": title, "chunks": count, "embedded": bool(embeddings)}

    def add_file(self, owner_user_id: str, path: Path, *, title: str = "") -> dict[str, Any]:
        text = parse_document(path)
        return self.add_text(
            owner_user_id,
            title or path.name,
            text,
            source_type=path.suffix.lower().lstrip(".") or "file",
            source_id=str(path),
            source_label=path.name,
        )

    @staticmethod
    def _cosine(left: Sequence[float], right: Sequence[float]) -> float:
        if not left or not right or len(left) != len(right):
            return 0.0
        dot = sum(a * b for a, b in zip(left, right))
        ln = math.sqrt(sum(a * a for a in left))
        rn = math.sqrt(sum(b * b for b in right))
        return dot / (ln * rn) if ln and rn else 0.0

    def search(self, owner_user_id: str, query: str, *, limit: int = 5, allow_public: bool = True) -> list[dict[str, Any]]:
        fts_rows = self.store.search_chunks_fts(query, owner_user_id=owner_user_id, limit=max(20, limit * 4))
        if not allow_public:
            fts_rows = [row for row in fts_rows if row.get("owner_user_id") == owner_user_id]
        candidates: dict[str, dict[str, Any]] = {str(row["id"]): row for row in fts_rows}
        dense = self.embedder.embed([query]) if self.embedder.available else None
        if dense:
            vector = dense[0]
            for row in self.store.all_chunks(owner_user_id=owner_user_id, limit=5000):
                chunk_vector = _vector_list(row.get("embedding"))
                score = self._cosine(vector, chunk_vector)
                if score <= 0:
                    continue
                existing = candidates.get(str(row["id"]))
                if existing is None:
                    row["score"] = score
                    candidates[str(row["id"])] = row
                else:
                    existing["score"] = float(existing.get("score") or 0) + score
        ranked = sorted(
            candidates.values(),
            key=lambda row: (float(row.get("score") or 0), -abs(float(row.get("rank") or 0))),
            reverse=True,
        )
        output: list[dict[str, Any]] = []
        for row in ranked[:limit]:
            output.append(
                {
                    "chunk_id": row.get("id"),
                    "content": row.get("content") or "",
                    "source": row.get("source_label") or row.get("title") or row.get("source_type") or "知识库",
                    "document_id": row.get("document_id"),
                    "score": round(float(row.get("score") or 0), 4),
                }
            )
        return output

    @staticmethod
    def _notice_event_text(entry: dict) -> tuple[str, str]:
        bucket_titles = {"must": "必看", "optional": "可选参加", "info": "了解知悉", "filtered": "已过滤"}
        event = entry.get("event") if isinstance(entry.get("event"), dict) else {}
        event_class = str(entry.get("event_class") or "")
        bucket = str(entry.get("bucket") or {"A": "must", "B": "must", "C": "optional", "D": "info", "E": "filtered"}.get(event_class, "info"))
        bucket_label = bucket_titles.get(bucket, "通知")
        title = str(entry.get("title") or event.get("title") or entry.get("summary") or "通知").strip()
        content = str(entry.get("content") or event.get("content") or entry.get("summary") or "").strip()
        action = str(entry.get("notice_action") or event.get("action") or entry.get("action") or "").strip()
        lines = [
            f"分类：{bucket_label}（{event_class}）",
            f"标题：{title}",
            f"内容：{content or title}",
        ]
        if action and action not in {title, content}:
            lines.append("动作：" + action)
        audience = str(entry.get("audience") or "").strip()
        if audience:
            lines.append("对象：" + audience)
        deadline = str(entry.get("deadline_iso") or event.get("deadline") or "").strip()
        if deadline:
            lines.append("截止：" + deadline.replace("T", " ")[:16])
        start = str(entry.get("event_start") or event.get("event_start") or "").strip()
        if start:
            lines.append("时间：" + start.replace("T", " ")[:16])
        venue = str(entry.get("venue") or event.get("venue") or "").strip()
        if venue:
            lines.append("地点：" + venue)
        eligibility = entry.get("eligibility") or event.get("eligibility") or []
        if eligibility:
            lines.append("要求：" + "；".join(str(item) for item in eligibility[:4]))
        materials = entry.get("materials") or event.get("materials") or []
        if materials:
            lines.append("需带：" + "、".join(str(item) for item in materials[:4]))
        links = entry.get("links") or event.get("links") or []
        if links:
            lines.append("链接：" + " ".join(str(item) for item in links[:2]))
        group = str(entry.get("group") or "").strip()
        sender = str(entry.get("sender") or "").strip()
        if group or sender:
            lines.append("来源：" + " · ".join(part for part in (group, sender) if part))
        return f"通知·{bucket_label}·{title[:40]}", "\n".join(lines)

    def sync_notices(self, owner_user_id: str = "") -> int:
        """把现有通知/待办增量索引成文档。调用方按需触发，避免每次启动全量扫。"""
        connection = self.store._connect()
        try:
            digests = connection.execute(
                "SELECT id, payload, created_at FROM digests ORDER BY id DESC LIMIT 40"
            ).fetchall()
            messages = connection.execute(
                "SELECT msg_id, group_name, content, ts FROM messages ORDER BY ts DESC LIMIT 1000"
            ).fetchall()
            tasks = connection.execute(
                "SELECT id, summary, action, deadline, groups, sender, status FROM tasks ORDER BY id DESC LIMIT 1000"
            ).fetchall()
        finally:
            connection.close()
        added = 0
        seen_events: set[str] = set()
        structured = 0
        for row in digests:
            try:
                entries = json.loads(row["payload"] or "[]")
            except (TypeError, ValueError):
                continue
            if not isinstance(entries, list):
                continue
            for entry in entries:
                if not isinstance(entry, dict) or not entry.get("event_class"):
                    continue
                event_class = str(entry.get("event_class") or "")
                if event_class == "E":
                    continue
                event_id = str(entry.get("event_id") or "")
                if not event_id:
                    event_id = hashlib.sha1(
                        (str(entry.get("summary") or "") + "|" + str(entry.get("msg_id") or "")).encode("utf-8")
                    ).hexdigest()[:16]
                if event_id in seen_events:
                    continue
                seen_events.add(event_id)
                title, text = self._notice_event_text(entry)
                added += self.add_text(
                    owner_user_id,
                    title,
                    text,
                    source_type="notice",
                    source_id=f"event:{event_id}",
                    source_label=title,
                )["chunks"]
                structured += 1
        if structured == 0:
            # 老库还没有规则 v3 摘要时退回原始消息索引，保证 /kb 与搜索有内容可查。
            for row in messages:
                text = str(row["content"] or "").strip()
                if len(text) < 8:
                    continue
                title = f"通知 {row['group_name']} {row['ts']}"
                added += self.add_text(
                    owner_user_id,
                    title,
                    text,
                    source_type="notice",
                    source_id=str(row["msg_id"]),
                    source_label=title,
                )["chunks"]
        for row in tasks:
            text = f"待办：{row['summary']}\n动作：{row['action']}\n截止：{row['deadline']}\n状态：{row['status']}"
            title = f"待办 #{row['id']} {row['summary'][:30]}"
            added += self.add_text(
                owner_user_id,
                title,
                text,
                source_type="task",
                source_id=str(row["id"]),
                source_label=title,
            )["chunks"]
        return added
