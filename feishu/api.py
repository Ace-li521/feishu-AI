"""飞书 API 封装"""
import json
from lark_oapi.api.im.v1 import (
    CreateChatRequest, CreateChatRequestBody,
    CreateMessageRequest, CreateMessageRequestBody
)
from feishu_bot_simple.core.logger import logger


class FeishuAPI:
    """飞书 API"""
    
    def __init__(self, lark_client):
        self.client = lark_client
    
    def create_group_and_notify(
        self,
        questioner_open_id: str,
        questioner_name: str,
        oncall_persons: list,
        question_summary: str,
        original_question: str
    ) -> dict:
        """创建群聊并发送通知"""
        # 构建群成员列表
        member_ids = [questioner_open_id]
        oncall_names = []
        for person in oncall_persons:
            if person.get("open_id"):
                member_ids.append(person["open_id"])
                oncall_names.append(person.get("name", "值班人员"))
        
        # 创建群聊
        group_name = f"SRE协助-{question_summary[:15]}"
        try:
            req = CreateChatRequest.builder().request_body(
                CreateChatRequestBody.builder()
                .name(group_name)
                .user_id_list(member_ids)
                .build()
            ).build()
            resp = self.client.im.v1.chat.create(req)
            
            if not resp.success():
                return {"success": False, "error": f"创建群失败: {resp.msg}"}
            
            chat_id = resp.data.chat_id
        except Exception as e:
            return {"success": False, "error": f"创建群异常: {str(e)}"}
        
        # 发送消息
        at_list = " ".join(f'<at user_id="{p.get("open_id")}"></at>' for p in oncall_persons if p.get("open_id"))
        message_content = {
            "text": f"{at_list}\n\n📋 问题描述：\n{original_question}\n\n👤 提问人：{questioner_name}"
        }
        
        try:
            msg_req = CreateMessageRequest.builder().receive_id_type("chat_id").request_body(
                CreateMessageRequestBody.builder()
                .receive_id(chat_id)
                .msg_type("text")
                .content(json.dumps(message_content))
                .build()
            ).build()
            self.client.im.v1.message.create(msg_req)
        except Exception as e:
            logger.warning(f"[Feishu] 发送消息失败: {e}")
        
        return {
            "success": True,
            "chat_id": chat_id,
            "group_name": group_name,
            "oncall_persons": oncall_names
        }
