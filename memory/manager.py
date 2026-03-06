"""长期记忆管理器 - 借鉴 OpenClaw/Memelord 的记忆架构

字段设计参考:
- category: correction / insight / user_input / general
- confidence: 0~1，用户明确告知的=1.0，AI推断的=0.5
- importance: 0~1，影响检索排序
- weight: 综合权重，随使用反馈动态调整
- hit_count: 被检索命中次数
- useful_count: 被标记为有用的次数
- tags: 便于过滤的标签
- source: 来源（user_correction / auto_extract / manual_import）
"""
import time
import math
import asyncio
from typing import List, Optional, Dict
from feishu_bot_simple.core.logger import logger

try:
    import chromadb
    HAS_CHROMADB = True
except ImportError:
    HAS_CHROMADB = False
    logger.warning("[Memory] chromadb 未安装，记忆功能不可用。pip install chromadb")


# 不同类别的初始权重（参考 Memelord：用户纠正 > 用户输入 > AI洞察）
CATEGORY_INITIAL_WEIGHT = {
    "correction": 1.5,    # 纠正类最高，用户明确指出的错误
    "user_input": 1.2,    # 用户主动告知的信息
    "insight": 1.0,       # AI 在解决问题中发现的
    "general": 0.8,       # 一般经验
}

# 时间衰减因子（每天衰减比例，参考 Memelord 的 0.995）
DECAY_RATE = 0.995


class MemoryManager:
    """经验记忆管理器 - 单例，借鉴 OpenClaw 记忆架构"""

    _instance = None
    TOP_K = 3
    SIMILARITY_THRESHOLD = 0.5
    COLLECTION_NAME = "experiences_v2"

    @classmethod
    def get_instance(cls) -> "MemoryManager":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def __init__(self):
        self._client = None
        self._collection = None
        self._ready = False
        self._lock = asyncio.Lock()

    def init(self, persist_dir: str = "./memory_data"):
        """初始化 ChromaDB"""
        if not HAS_CHROMADB:
            return False
        try:
            self._client = chromadb.PersistentClient(path=persist_dir)
            self._collection = self._client.get_or_create_collection(
                name=self.COLLECTION_NAME,
                metadata={"hnsw:space": "cosine"}
            )
            self._ready = True
            count = self._collection.count()
            logger.info(f"[Memory] 初始化完成，已有 {count} 条经验")
            return True
        except Exception as e:
            logger.error(f"[Memory] 初始化失败: {e}")
            return False

    @property
    def ready(self) -> bool:
        return self._ready

    def save(
        self,
        problem: str,
        solution: str,
        category: str = "general",
        confidence: float = 0.8,
        importance: float = 0.5,
        tags: str = "",
        source: str = "auto_extract",
    ) -> bool:
        """保存一条经验（同步，用于导入等场景）"""
        return self._save_sync(problem, solution, category, confidence, importance, tags, source)

    async def save_async(
        self,
        problem: str,
        solution: str,
        category: str = "general",
        confidence: float = 0.8,
        importance: float = 0.5,
        tags: str = "",
        source: str = "auto_extract",
    ) -> bool:
        """保存一条经验（异步加锁，用于并发场景）"""
        async with self._lock:
            return self._save_sync(problem, solution, category, confidence, importance, tags, source)

    def _save_sync(
        self, problem, solution, category, confidence, importance, tags, source
    ) -> bool:
        """保存一条经验"""
        if not self._ready:
            return False
        try:
            doc_id = f"exp_{int(time.time() * 1000)}"
            document = f"问题: {problem}\n解决方案: {solution}"
            initial_weight = CATEGORY_INITIAL_WEIGHT.get(category, 0.8)
            self._collection.add(
                ids=[doc_id],
                documents=[document],
                metadatas=[{
                    "problem": problem,
                    "solution": solution,
                    "category": category,
                    "confidence": str(confidence),
                    "importance": str(importance),
                    "weight": str(initial_weight),
                    "tags": tags,
                    "source": source,
                    "hit_count": "0",
                    "useful_count": "0",
                    "created_at": str(time.time()),
                    "updated_at": str(time.time()),
                }]
            )
            logger.info(f"[Memory] 已保存经验 [{category}] w={initial_weight}: {problem[:50]}...")
            return True
        except Exception as e:
            logger.error(f"[Memory] 保存失败: {e}")
            return False

    def _calc_effective_weight(self, meta: dict, distance: float) -> float:
        """计算有效权重 = 语义相似度 × 基础权重 × 时间衰减 × 置信度"""
        similarity = 1 - distance
        weight = float(meta.get("weight", "1.0"))
        confidence = float(meta.get("confidence", "0.8"))
        created_at = float(meta.get("created_at", str(time.time())))
        days_old = (time.time() - created_at) / 86400
        time_decay = math.pow(DECAY_RATE, days_old)
        return similarity * weight * time_decay * confidence

    def search(self, query: str, top_k: int = None) -> List[Dict]:
        """检索相关经验，按有效权重排序"""
        if not self._ready or self._collection.count() == 0:
            return []
        # 多取一些，然后按权重重排
        fetch_k = min((top_k or self.TOP_K) * 3, self._collection.count())
        try:
            results = self._collection.query(query_texts=[query], n_results=fetch_k)
            candidates = []
            for i, doc_id in enumerate(results["ids"][0]):
                distance = results["distances"][0][i] if results.get("distances") else 0
                if distance > self.SIMILARITY_THRESHOLD:
                    continue
                meta = results["metadatas"][0][i]
                effective_weight = self._calc_effective_weight(meta, distance)
                candidates.append({
                    "id": doc_id,
                    "problem": meta.get("problem", ""),
                    "solution": meta.get("solution", ""),
                    "category": meta.get("category", ""),
                    "confidence": float(meta.get("confidence", "0.8")),
                    "weight": float(meta.get("weight", "1.0")),
                    "tags": meta.get("tags", ""),
                    "source": meta.get("source", ""),
                    "effective_weight": round(effective_weight, 4),
                    "relevance": round(1 - distance, 3),
                })
                # 更新命中次数
                self._increment_hit(doc_id, meta)

            # 按有效权重排序，取 top_k
            candidates.sort(key=lambda x: x["effective_weight"], reverse=True)
            final = candidates[:top_k or self.TOP_K]
            logger.info(f"[Memory] 检索到 {len(final)} 条相关经验")
            return final
        except Exception as e:
            logger.error(f"[Memory] 检索失败: {e}")
            return []

    def _increment_hit(self, doc_id: str, meta: dict):
        """增加命中计数"""
        try:
            hit_count = int(meta.get("hit_count", "0")) + 1
            self._collection.update(
                ids=[doc_id],
                metadatas=[{**meta, "hit_count": str(hit_count)}]
            )
        except Exception:
            pass

    def report_useful(self, doc_id: str):
        """反馈某条经验有用，提升权重"""
        if not self._ready:
            return
        try:
            result = self._collection.get(ids=[doc_id])
            if not result["ids"]:
                return
            meta = result["metadatas"][0]
            useful_count = int(meta.get("useful_count", "0")) + 1
            weight = float(meta.get("weight", "1.0"))
            # 每次有用反馈，权重提升 10%，上限 3.0
            new_weight = min(weight * 1.1, 3.0)
            meta.update({
                "useful_count": str(useful_count),
                "weight": str(round(new_weight, 3)),
                "updated_at": str(time.time()),
            })
            self._collection.update(ids=[doc_id], metadatas=[meta])
            logger.info(f"[Memory] 经验 {doc_id} 标记有用，权重 {weight:.2f} → {new_weight:.2f}")
        except Exception as e:
            logger.warning(f"[Memory] 反馈失败: {e}")

    def report_useless(self, doc_id: str):
        """反馈某条经验无用，降低权重"""
        if not self._ready:
            return
        try:
            result = self._collection.get(ids=[doc_id])
            if not result["ids"]:
                return
            meta = result["metadatas"][0]
            weight = float(meta.get("weight", "1.0"))
            new_weight = max(weight * 0.8, 0.1)  # 衰减 20%，下限 0.1
            meta.update({
                "weight": str(round(new_weight, 3)),
                "updated_at": str(time.time()),
            })
            self._collection.update(ids=[doc_id], metadatas=[meta])
            logger.info(f"[Memory] 经验 {doc_id} 标记无用，权重 {weight:.2f} → {new_weight:.2f}")
        except Exception as e:
            logger.warning(f"[Memory] 反馈失败: {e}")

    def delete_similar(self, query: str, threshold: float = 0.3) -> int:
        """删除与 query 相似的经验（用于纠正时清除错误记忆）"""
        if not self._ready or self._collection.count() == 0:
            return 0
        try:
            k = min(5, self._collection.count())
            results = self._collection.query(query_texts=[query], n_results=k)
            to_delete = []
            for i, doc_id in enumerate(results["ids"][0]):
                distance = results["distances"][0][i] if results.get("distances") else 1
                if distance < threshold:
                    to_delete.append(doc_id)
            if to_delete:
                self._collection.delete(ids=to_delete)
                logger.info(f"[Memory] 已删除 {len(to_delete)} 条旧经验")
            return len(to_delete)
        except Exception as e:
            logger.error(f"[Memory] 删除失败: {e}")
            return 0

    def contradict(self, old_problem: str, new_problem: str, new_solution: str, category: str = "correction") -> bool:
        """纠正经验（同步）"""
        return self._contradict_sync(old_problem, new_problem, new_solution, category)

    async def contradict_async(self, old_problem: str, new_problem: str, new_solution: str, category: str = "correction") -> bool:
        """纠正经验（异步加锁，删除+写入原子操作）"""
        async with self._lock:
            return self._contradict_sync(old_problem, new_problem, new_solution, category)

    def _contradict_sync(self, old_problem, new_problem, new_solution, category) -> bool:
        """纠正经验：删除旧的错误记忆，保存正确的（高置信度）"""
        deleted = self.delete_similar(old_problem)
        logger.info(f"[Memory] 纠正: 删除 {deleted} 条旧记忆，保存新记忆")
        return self._save_sync(
            new_problem, new_solution,
            category=category,
            confidence=1.0,
            importance=0.8,
            tags="",
            source="user_correction",
        )

    def build_prompt_section(self, query: str) -> str:
        """根据用户问题构建记忆注入的 prompt 片段"""
        experiences = self.search(query)
        if not experiences:
            return ""
        lines = ["## 历史经验参考（仅供参考，请结合实际情况）："]
        for i, exp in enumerate(experiences, 1):
            lines.append(f"{i}. [{exp['category']}] 问题: {exp['problem']}")
            lines.append(f"   解决: {exp['solution']}")
            lines.append(f"   权重: {exp['effective_weight']} | 置信度: {exp['confidence']}")
            if exp.get("tags"):
                lines.append(f"   标签: {exp['tags']}")
        return "\n".join(lines)

    def count(self) -> int:
        if not self._ready:
            return 0
        return self._collection.count()

    def load_from_file(self, filepath: str) -> int:
        """从 JSON 文件批量导入经验

        文件格式:
        [
            {
                "problem": "xxx",
                "solution": "xxx",
                "category": "user_input",
                "confidence": 1.0,
                "importance": 0.8,
                "tags": "nginx,负责人",
                "source": "manual_import"
            },
            ...
        ]
        """
        if not self._ready:
            return 0
        import json
        try:
            with open(filepath, "r", encoding="utf-8") as f:
                items = json.load(f)
            count = 0
            for item in items:
                if self.save(
                    problem=item.get("problem", ""),
                    solution=item.get("solution", ""),
                    category=item.get("category", "general"),
                    confidence=item.get("confidence", 0.8),
                    importance=item.get("importance", 0.5),
                    tags=item.get("tags", ""),
                    source=item.get("source", "manual_import"),
                ):
                    count += 1
            logger.info(f"[Memory] 从 {filepath} 导入 {count} 条经验")
            return count
        except Exception as e:
            logger.error(f"[Memory] 导入失败: {e}")
            return 0


# 全局单例
memory_manager = MemoryManager.get_instance()
