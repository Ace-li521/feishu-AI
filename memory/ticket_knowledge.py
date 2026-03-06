"""工单知识库 - 从工单系统导入的问题和负责人信息

用户问"xxx问题找谁"时，向量搜索匹配历史工单，返回负责人。
"""
import time
import asyncio
import json
from typing import List, Dict, Optional
from feishu_bot_simple.core.logger import logger

try:
    import chromadb
    HAS_CHROMADB = True
except ImportError:
    HAS_CHROMADB = False


class TicketKnowledgeStore:
    """工单知识库 - ChromaDB 实现"""

    _instance = None
    COLLECTION_NAME = "ticket_knowledge"

    @classmethod
    def get_instance(cls) -> "TicketKnowledgeStore":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def __init__(self):
        self._client = None
        self._collection = None
        self._ready = False

    def init(self, persist_dir: str = "./memory_data") -> bool:
        if not HAS_CHROMADB:
            logger.warning("[TicketKnowledge] chromadb 未安装")
            return False
        try:
            self._client = chromadb.PersistentClient(path=persist_dir)
            self._collection = self._client.get_or_create_collection(
                name=self.COLLECTION_NAME,
                metadata={"hnsw:space": "cosine"}
            )
            self._ready = True
            logger.info(f"[TicketKnowledge] 初始化完成，已有 {self._collection.count()} 条工单")
            return True
        except Exception as e:
            logger.error(f"[TicketKnowledge] 初始化失败: {e}")
            return False

    @property
    def ready(self) -> bool:
        return self._ready

    def bulk_import(self, tickets: List[Dict]) -> int:
        """批量导入工单数据
        
        每条 ticket 需要:
            ticket_id, project, category, subject, tags (str),
            assignee_userid, assignee_name, status, open_date
        """
        if not self._ready or not tickets:
            return 0
        
        # 先清空旧数据（全量导入）
        if self._collection.count() > 0:
            all_ids = self._collection.get()["ids"]
            if all_ids:
                # ChromaDB 批量删除有上限，分批删
                for i in range(0, len(all_ids), 5000):
                    self._collection.delete(ids=all_ids[i:i+5000])
            logger.info(f"[TicketKnowledge] 已清空旧数据")
        
        ids = []
        documents = []
        metadatas = []
        
        for t in tickets:
            subject = t.get("subject", "").strip()
            if not subject:
                continue
            
            tags = t.get("tags", "")
            # 向量文档 = subject + tags
            doc = f"{subject} | {tags}" if tags else subject
            
            tid = t.get("ticket_id", "")
            ids.append(f"tk_{tid}")
            documents.append(doc)
            metadatas.append({
                "ticket_id": tid,
                "project": t.get("project", ""),
                "category": t.get("category", ""),
                "subject": subject,
                "assignee_userid": t.get("assignee_userid", ""),
                "assignee_name": t.get("assignee_name", ""),
                "status": t.get("status", ""),
                "open_date": t.get("open_date", ""),
            })
        
        if not ids:
            return 0
        
        # ChromaDB 批量写入有上限，分批
        batch_size = 5000
        total = 0
        for i in range(0, len(ids), batch_size):
            self._collection.add(
                ids=ids[i:i+batch_size],
                documents=documents[i:i+batch_size],
                metadatas=metadatas[i:i+batch_size],
            )
            total += len(ids[i:i+batch_size])
        
        logger.info(f"[TicketKnowledge] 导入 {total} 条工单")
        return total

    def search(self, query: str, project: str = None, top_k: int = 5) -> List[Dict]:
        """搜索相关工单"""
        if not self._ready or self._collection.count() == 0:
            return []
        try:
            where = {"project": project} if project else None
            n = min(top_k, self._collection.count())
            results = self._collection.query(
                query_texts=[query],
                where=where,
                n_results=n,
            )
            items = []
            for i, doc_id in enumerate(results["ids"][0]):
                meta = results["metadatas"][0][i]
                distance = results["distances"][0][i] if results.get("distances") else 0
                if distance > 0.6:
                    continue
                items.append({
                    "ticket_id": meta.get("ticket_id", ""),
                    "subject": meta.get("subject", ""),
                    "project": meta.get("project", ""),
                    "category": meta.get("category", ""),
                    "assignee_name": meta.get("assignee_name", ""),
                    "assignee_userid": meta.get("assignee_userid", ""),
                    "status": meta.get("status", ""),
                    "open_date": meta.get("open_date", ""),
                    "relevance": round(1 - distance, 3),
                })
            return items
        except Exception as e:
            logger.error(f"[TicketKnowledge] 搜索失败: {e}")
            return []

    def count(self) -> int:
        if not self._ready:
            return 0
        return self._collection.count()


ticket_knowledge = TicketKnowledgeStore.get_instance()
