"""L2 用户画像 - 结构化存储

存储用户的可变属性（预算、偏好、角色等），新值覆盖旧值，不会冲突。
使用 JSON 文件持久化，按 user_id 隔离。
"""
import os
import json
import time
import asyncio
from typing import Optional, Dict
from feishu_bot_simple.core.logger import logger


class UserProfileStore:
    """用户画像存储 - 结构化 key-value，新值覆盖旧值"""

    _instance = None

    @classmethod
    def get_instance(cls) -> "UserProfileStore":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def __init__(self):
        self._profiles: Dict[str, Dict] = {}
        self._filepath: str = ""
        self._ready = False
        self._lock = asyncio.Lock()

    def init(self, persist_dir: str = "./memory_data") -> bool:
        """初始化，从文件加载已有画像"""
        try:
            os.makedirs(persist_dir, exist_ok=True)
            self._filepath = os.path.join(persist_dir, "user_profiles.json")
            if os.path.exists(self._filepath):
                with open(self._filepath, "r", encoding="utf-8") as f:
                    self._profiles = json.load(f)
            self._ready = True
            logger.info(f"[Profile] 初始化完成，已有 {len(self._profiles)} 个用户画像")
            return True
        except Exception as e:
            logger.error(f"[Profile] 初始化失败: {e}")
            return False

    @property
    def ready(self) -> bool:
        return self._ready

    def _save_to_disk(self):
        """持久化到文件"""
        try:
            with open(self._filepath, "w", encoding="utf-8") as f:
                json.dump(self._profiles, f, ensure_ascii=False, indent=2)
        except Exception as e:
            logger.error(f"[Profile] 持久化失败: {e}")

    def get(self, user_id: str) -> Dict:
        """获取用户画像"""
        if not self._ready:
            return {}
        return self._profiles.get(user_id, {})

    def update(self, user_id: str, fields: Dict) -> bool:
        """更新用户画像，新值覆盖旧值"""
        if not self._ready or not fields:
            return False
        try:
            if user_id not in self._profiles:
                self._profiles[user_id] = {}
            for key, value in fields.items():
                if key.startswith("_"):
                    continue
                self._profiles[user_id][key] = value
            self._profiles[user_id]["_updated_at"] = str(time.time())
            self._save_to_disk()
            logger.info(f"[Profile] 更新用户 {user_id}: {list(fields.keys())}")
            return True
        except Exception as e:
            logger.error(f"[Profile] 更新失败: {e}")
            return False

    async def update_async(self, user_id: str, fields: Dict) -> bool:
        """异步更新"""
        async with self._lock:
            return self.update(user_id, fields)

    def delete_field(self, user_id: str, field: str) -> bool:
        """删除某个字段"""
        if not self._ready:
            return False
        profile = self._profiles.get(user_id, {})
        if field in profile:
            del profile[field]
            profile["_updated_at"] = str(time.time())
            self._save_to_disk()
            return True
        return False

    def build_prompt_section(self, user_id: str) -> str:
        """构建注入 system prompt 的用户画像片段"""
        profile = self.get(user_id)
        if not profile:
            return ""
        lines = ["## 当前用户信息（以此为准，如与历史对话矛盾，以这里为准）："]
        for key, value in profile.items():
            if key.startswith("_"):
                continue
            lines.append(f"- {key}: {value}")
        return "\n".join(lines)

    def count(self) -> int:
        return len(self._profiles)


profile_store = UserProfileStore.get_instance()
