"""飞书消息处理"""
import re
import json
import asyncio
from lark_oapi.api.im.v1 import ReplyMessageRequest, ReplyMessageRequestBody
from lark_oapi.api.contact.v3 import GetUserRequest
from feishu_bot_simple.core.logger import logger


class LRUCache:
    """简单 LRU 缓存用于消息去重"""
    def __init__(self, capacity: int):
        self.capacity = capacity
        self.cache = {}
    
    def __contains__(self, key):
        return key in self.cache
    
    def add(self, key):
        if len(self.cache) >= self.capacity:
            oldest = next(iter(self.cache))
            del self.cache[oldest]
        self.cache[key] = True


class MessageHandler:
    """飞书消息处理器"""
    
    def __init__(self, lark_client, ai_client, loop):
        self.lark_client = lark_client
        self.ai_client = ai_client
        self.loop = loop
        self.cache = LRUCache(1000)
    
    def get_user_name(self, open_id: str) -> str:
        """获取用户姓名"""
        try:
            req = GetUserRequest.builder().user_id(open_id).user_id_type("open_id").build()
            resp = self.lark_client.contact.v3.user.get(req)
            if resp.success() and resp.data and resp.data.user:
                return resp.data.user.name or open_id
        except:
            pass
        return open_id
    
    def send_reply(self, msg_id: str, content: str):
        """发送回复"""
        request = ReplyMessageRequest.builder() \
            .message_id(msg_id) \
            .request_body(ReplyMessageRequestBody.builder()
                .content(json.dumps({"text": content}))
                .msg_type("text")
                .build()) \
            .build()
        response = self.lark_client.im.v1.message.reply(request)
        if not response.success():
            logger.error(f"回复失败: {response.code} - {response.msg}")
    
    async def handle_async(self, msg_id: str, user_id: str, user_name: str, text: str):
        """异步处理消息"""
        try:
            logger.info(f"[消息] {user_name}: {text}")
            answer = await self.ai_client.chat(user_id, user_name, text)
            logger.info(f"[回答] {answer[:100]}...")
            self.send_reply(msg_id, answer)
        except Exception as e:
            logger.error(f"[错误] {str(e)}")
            self.send_reply(msg_id, f"抱歉，处理出错了: {str(e)}")
    
    def handle(self, data) -> None:
        """处理飞书消息事件"""
        message = data.event.message
        msg_id = message.message_id
        
        # 去重
        if msg_id in self.cache:
            return
        self.cache.add(msg_id)
        
        # 解析消息
        try:
            text = json.loads(message.content).get("text", "")
        except:
            text = message.content
        
        text = re.sub(r'@_user_\d+\s*', '', text).strip()
        if not text:
            self.send_reply(msg_id, "请输入你的问题~")
            return
        
        user_id = data.event.sender.sender_id.open_id
        user_name = self.get_user_name(user_id)
        
        # 清空历史
        if text.lower() in ["清空", "清空历史", "重置", "reset"]:
            self.ai_client.clear_history(user_id)
            self.send_reply(msg_id, "✅ 对话历史已清空")
            return
        
        # 异步处理
        if self.loop:
            asyncio.run_coroutine_threadsafe(
                self.handle_async(msg_id, user_id, user_name, text),
                self.loop
            )
