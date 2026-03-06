"""文档知识库 - 从飞书文档提炼的知识点

AI 通过 fetch-doc 拿到文档后，提炼成知识点存入向量库。
下次类似问题直接检索，不用再调飞书 API。
"""
import time
import asyncio
from typing import List, Dict, Optional
from feishu_bot_simple.core.logger import logger

try:
    import chromadb
    HAS_CHROMADB = True
except ImportError:
    HAS_CHROMADB = False


class DocKnowledgeStore:
    """文档知识库 - ChromaDB 实现"""

    _instance = None
    COLLECTION_NAME = "doc_knowledge"

    @classmethod
    def get_instance(cls) -> "DocKnowledgeStore":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def __init__(self):
        self._client = None
        self._collection = None
        self._ready = False
        self._lock = asyncio.Lock()

    def init(self, persist_dir: str = "./memory_data") -> bool:
        if not HAS_CHROMADB:
            logger.warning("[DocKnowledge] chromadb 未安装")
            return False
        try:
            self._client = chromadb.PersistentClient(path=persist_dir)
            self._collection = self._client.get_or_create_collection(
                name=self.COLLECTION_NAME,
                metadata={"hnsw:space": "cosine"}
            )
            self._ready = True
            logger.info(f"[DocKnowledge] 初始化完成，已有 {self._collection.count()} 条知识")
            return True
        except Exception as e:
            logger.error(f"[DocKnowledge] 初始化失败: {e}")
            return False

    @property
    def ready(self) -> bool:
        return self._ready

    def save_points(self, doc_id: str, doc_title: str, domain: str,
                    points: List[str]) -> int:
        """保存提炼的知识点，同 doc_id 先删后存"""
        if not self._ready or not points:
            return 0
        try:
            # 去重：删掉同 doc_id 的旧知识
            existing = self._collection.get(where={"doc_id": doc_id})
            if existing["ids"]:
                self._collection.delete(ids=existing["ids"])
                logger.info(f"[DocKnowledge] 删除 {doc_id} 旧知识 {len(existing['ids'])} 条")

            # 存入新知识点
            now = str(time.time())
            ids = []
            documents = []
            metadatas = []
            for i, point in enumerate(points):
                if not point.strip():
                    continue
                ids.append(f"dk_{doc_id}_{i}")
                documents.append(point.strip())
                metadatas.append({
                    "summary": point.strip()[:500],
                    "doc_id": doc_id,
                    "doc_title": doc_title,
                    "domain": domain,
                    "version": "1",
                    "created_at": now,
                })

            if ids:
                self._collection.add(ids=ids, documents=documents, metadatas=metadatas)
                logger.info(f"[DocKnowledge] 存入 {len(ids)} 条知识 (doc: {doc_title})")
            return len(ids)
        except Exception as e:
            logger.error(f"[DocKnowledge] 保存失败: {e}")
            return 0

    async def save_points_async(self, doc_id: str, doc_title: str, domain: str,
                                points: List[str]) -> int:
        async with self._lock:
            return self.save_points(doc_id, doc_title, domain, points)

    def search(self, query: str, domain: str = None, top_k: int = 5) -> List[Dict]:
        """检索知识点"""
        if not self._ready or self._collection.count() == 0:
            return []
        try:
            where = {"domain": domain} if domain else None
            n = min(top_k, self._collection.count())
            results = self._collection.query(
                query_texts=[query],
                where=where,
                n_results=n
            )
            items = []
            for i, doc_id in enumerate(results["ids"][0]):
                meta = results["metadatas"][0][i]
                distance = results["distances"][0][i] if results.get("distances") else 0
                if distance > 0.5:
                    continue
                items.append({
                    "summary": meta.get("summary", ""),
                    "doc_id": meta.get("doc_id", ""),
                    "doc_title": meta.get("doc_title", ""),
                    "domain": meta.get("domain", ""),
                    "relevance": round(1 - distance, 3),
                })
            return items
        except Exception as e:
            logger.error(f"[DocKnowledge] 检索失败: {e}")
            return []

    def build_prompt_section(self, query: str, domain: str = None) -> str:
        """构建注入 system prompt 的知识片段"""
        items = self.search(query, domain=domain, top_k=3)
        if not items:
            return ""
        lines = ["## 相关文档知识（来自飞书文档，可直接引用）："]
        for i, item in enumerate(items, 1):
            lines.append(f"{i}. {item['summary']}")
            lines.append(f"   来源: {item['doc_title']} ({item['doc_id']})")
        return "\n".join(lines)

    def count(self) -> int:
        if not self._ready:
            return 0
        return self._collection.count()

    def has_doc(self, doc_id: str) -> bool:
        """检查某个文档是否已提炼过"""
        if not self._ready:
            return False
        try:
            results = self._collection.get(where={"doc_id": doc_id})
            return len(results["ids"]) > 0
        except:
            return False


doc_knowledge = DocKnowledgeStore.get_instance()
