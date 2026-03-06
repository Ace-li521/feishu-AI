"""对话历史向量存储

使用 ChromaDB 存储用户对话历史，支持：
- 语义搜索历史对话
- 按用户隔离（每个用户只能搜自己的）
- AI 通过工具按需检索，不占用上下文
"""
import time
import asyncio
from typing import List, Dict
from feishu_bot_simple.core.logger import logger

try:
    import chromadb
    HAS_CHROMADB = True
except ImportError:
    HAS_CHROMADB = False


class HistoryStore:
    """对话历史向量存储 - ChromaDB 实现"""
    
    _instance = None
    COLLECTION_NAME = "chat_history"
    HISTORY_TTL = 30 * 24 * 3600  # 30天过期
    
    @classmethod
    def get_instance(cls) -> "HistoryStore":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance
    
    def __init__(self):
        self._client = None
        self._collection = None
        self._ready = False
        self._lock = asyncio.Lock()
    
    def init(self, persist_dir: str = "./memory_data"):
        """初始化"""
        if not HAS_CHROMADB:
            logger.warning("[HistoryStore] chromadb 未安装")
            return False
        try:
            self._client = chromadb.PersistentClient(path=persist_dir)
            self._collection = self._client.get_or_create_collection(
                name=self.COLLECTION_NAME,
                metadata={"hnsw:space": "cosine"}
            )
            self._ready = True
            logger.info(f"[HistoryStore] 初始化完成，已有 {self._collection.count()} 条对话")
            return True
        except Exception as e:
            logger.error(f"[HistoryStore] 初始化失败: {e}")
            return False
    
    @property
    def ready(self) -> bool:
        return self._ready
    
    def save(self, user_id: str, user_name: str, user_message: str, ai_response: str):
        """保存一轮对话"""
        if not self._ready:
            return False
        try:
            doc_id = f"chat_{user_id}_{int(time.time() * 1000)}"
            document = f"用户问：{user_message}\nAI答：{ai_response}"
            self._collection.add(
                ids=[doc_id],
                documents=[document],
                metadatas=[{
                    "user_id": user_id,
                    "user_name": user_name,
                    "user_message": user_message[:500],
                    "ai_response": ai_response[:1000],
                    "timestamp": str(time.time()),
                }]
            )
            return True
        except Exception as e:
            logger.error(f"[HistoryStore] 保存失败: {e}")
            return False
    
    async def save_async(self, user_id: str, user_name: str, user_message: str, ai_response: str):
        """异步保存"""
        async with self._lock:
            return self.save(user_id, user_name, user_message, ai_response)
    
    def search(self, user_id: str, query: str, top_k: int = 5) -> List[Dict]:
        """搜索用户的历史对话"""
        if not self._ready:
            return []
        try:
            all_results = self._collection.get(where={"user_id": user_id})
            if not all_results["ids"]:
                return []
            
            results = self._collection.query(
                query_texts=[query],
                where={"user_id": user_id},
                n_results=min(top_k, len(all_results["ids"]))
            )
            
            history = []
            for i, doc_id in enumerate(results["ids"][0]):
                meta = results["metadatas"][0][i]
                distance = results["distances"][0][i] if results.get("distances") else 0
                history.append({
                    "user_message": meta.get("user_message", ""),
                    "ai_response": meta.get("ai_response", ""),
                    "timestamp": float(meta.get("timestamp", 0)),
                    "relevance": round(1 - distance, 3),
                })
            
            history.sort(key=lambda x: x["relevance"], reverse=True)
            return history
        except Exception as e:
            logger.error(f"[HistoryStore] 搜索失败: {e}")
            return []
    
    def get_recent(self, user_id: str, limit: int = 10) -> List[Dict]:
        """获取用户最近的对话"""
        if not self._ready:
            return []
        try:
            results = self._collection.get(where={"user_id": user_id})
            if not results["ids"]:
                return []
            
            history = []
            for i, doc_id in enumerate(results["ids"]):
                meta = results["metadatas"][i]
                history.append({
                    "user_message": meta.get("user_message", ""),
                    "ai_response": meta.get("ai_response", ""),
                    "timestamp": float(meta.get("timestamp", 0)),
                })
            
            history.sort(key=lambda x: x["timestamp"], reverse=True)
            return history[:limit]
        except Exception as e:
            logger.error(f"[HistoryStore] 获取失败: {e}")
            return []
    
    def count(self, user_id: str = None) -> int:
        """统计对话数量"""
        if not self._ready:
            return 0
        try:
            if user_id:
                results = self._collection.get(where={"user_id": user_id})
                return len(results["ids"])
            return self._collection.count()
        except:
            return 0


history_store = HistoryStore.get_instance()
