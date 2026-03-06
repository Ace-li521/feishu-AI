"""AI 客户端 - 单 Agent + 渐进式披露 + 记忆系统"""
import asyncio
import json
import time
from collections import defaultdict
from anthropic import AsyncAnthropic

from feishu_bot_simple.core.config import (
    CLAUDE_API_KEY, CLAUDE_BASE_URL, CLAUDE_MODEL, 
    BASE_SYSTEM_PROMPT, FEISHU_MCP_URL
)
from feishu_bot_simple.core.logger import logger
from feishu_bot_simple.core.history_store import history_store
from feishu_bot_simple.skills import SkillRouter, build_skills_metadata, register_mcp_tools
from feishu_bot_simple.mcp import mcp_manager
from feishu_bot_simple.memory import memory_manager, profile_store, doc_knowledge
from feishu_bot_simple.memory.ticket_knowledge import ticket_knowledge
from feishu_bot_simple.tools import create_kiro_user, oncall_tools, query_kiro_credits

class AIClient:
    """单 Agent AI 客户端"""
    
    MAX_HISTORY = 50
    SESSION_TTL = 3600
    
    def __init__(self):
        self.client = AsyncAnthropic(api_key=CLAUDE_API_KEY, base_url=CLAUDE_BASE_URL)
        self.user_histories = defaultdict(list)
        self.user_routers = defaultdict(SkillRouter)
        self.user_locks = defaultdict(asyncio.Lock)
        self.user_last_active = {}
        self._mcp_initialized = False
    
    async def init_mcp(self):
        """初始化 MCP 连接并注册工具到技能"""
        if self._mcp_initialized:
            return
        
        connected = await mcp_manager.connect(FEISHU_MCP_URL)
        if connected:
            register_mcp_tools(mcp_manager.get_tools())
            logger.info("[AI] MCP 工具已注册到技能")
        self._mcp_initialized = True
    
    def _build_system_prompt(self, user_id: str, user_message: str = "") -> str:
        """构建 system prompt，包含用户画像 + 相关历史经验"""
        from datetime import datetime
        router = self.user_routers[user_id]
        now = datetime.now()
        weekdays = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
        time_str = f"当前时间：{now.strftime('%Y-%m-%d %H:%M')}（{weekdays[now.weekday()]}）"
        parts = [
            BASE_SYSTEM_PROMPT,
            "",
            f"## {time_str}",
            "",
            build_skills_metadata(),
            router.build_extra_system_prompt()
        ]
        # 注入用户画像（L2，优先级最高）
        if profile_store.ready:
            profile_section = profile_store.build_prompt_section(user_id)
            if profile_section:
                parts.append("")
                parts.append(profile_section)
        # 注入相关历史经验（L3）
        if user_message and memory_manager.ready:
            memory_section = memory_manager.build_prompt_section(user_message)
            if memory_section:
                parts.append("")
                parts.append(memory_section)
        # doc_knowledge 和 ticket_knowledge 改为工具调用，不再预注入
        return "\n".join(parts)
    
    def _compress_messages(self, messages: list, user_message: str, final_response: str):
        """压缩消息历史"""
        start_idx = len(messages) - 1
        while start_idx >= 0:
            msg = messages[start_idx]
            if msg["role"] == "user" and isinstance(msg["content"], str):
                break
            start_idx -= 1
        if start_idx < 0:
            return
        history_before = messages[:start_idx]
        compressed = [
            {"role": "user", "content": user_message},
            {"role": "assistant", "content": final_response}
        ]
        messages.clear()
        messages.extend(history_before + compressed)
    
    async def _execute_tool(self, tool_name: str, args: dict, router: SkillRouter,
                            user_id: str, user_name: str) -> str:
        """执行工具"""
        # 渐进式披露入口
        if tool_name == "skills":
            return router.handle(args)
        
        # 历史对话搜索
        if tool_name == "search_chat_history":
            query = args.get("query", "")
            limit = args.get("limit", 5)
            results = history_store.search(user_id, query, top_k=limit)
            if not results:
                return "没有找到相关的历史对话"
            lines = ["找到以下相关历史对话："]
            for i, r in enumerate(results, 1):
                lines.append(f"\n{i}. 用户问：{r['user_message']}")
                lines.append(f"   AI答：{r['ai_response']}")
            return "\n".join(lines)
        
        # 获取最近对话
        if tool_name == "get_recent_history":
            limit = args.get("limit", 10)
            results = history_store.get_recent(user_id, limit=limit)
            if not results:
                return "暂无历史对话记录"
            lines = ["最近的对话记录："]
            for i, r in enumerate(results, 1):
                lines.append(f"\n{i}. 用户问：{r['user_message']}")
                lines.append(f"   AI答：{r['ai_response']}")
            return "\n".join(lines)
        
        source = router.get_tool_source(tool_name)
        
        # 本地知识库工具（可能挂在 mcp 类型的技能下，所以优先匹配）
        if tool_name == "search_doc_knowledge":
            query = args.get("query", "")
            domain = args.get("domain")
            top_k = args.get("top_k", 5)
            if not doc_knowledge.ready:
                return "文档知识库未就绪"
            items = doc_knowledge.search(query, domain=domain, top_k=top_k)
            if not items:
                return "未找到相关文档知识"
            lines = ["找到以下相关知识："]
            for i, item in enumerate(items, 1):
                lines.append(f"{i}. {item['summary']}")
                lines.append(f"   来源: {item['doc_title']} ({item['doc_id']})")
            return "\n".join(lines)
        
        if tool_name == "search_ticket_knowledge":
            query = args.get("query", "")
            project = args.get("project")
            top_k = args.get("top_k", 5)
            if not ticket_knowledge.ready:
                return "工单知识库未就绪"
            items = ticket_knowledge.search(query, project=project, top_k=top_k)
            if not items:
                return "未找到相关工单记录"
            lines = ["找到以下相关工单："]
            for i, item in enumerate(items, 1):
                lines.append(f"{i}. [{item['project']}] {item['subject']}")
                lines.append(f"   负责人: {item['assignee_name']} | 状态: {item['status']} | 时间: {item['open_date']}")
            return "\n".join(lines)
        
        # MCP 工具
        if source == "mcp":
            result = await mcp_manager.call_tool(tool_name, args)
            # fetch-doc 返回后，异步提炼知识存入向量库
            if tool_name == "fetch-doc" and result and doc_knowledge.ready:
                doc_id = args.get("doc_id", "")
                if doc_id and not doc_knowledge.has_doc(doc_id):
                    asyncio.create_task(self._extract_doc_knowledge(doc_id, result))
            return result
        
        # 本地工具
        if tool_name == "create_kiro_user":
            return create_kiro_user(args.get("emails", []))
        
        if tool_name == "query_kiro_credits":
            return query_kiro_credits(
                user_email=args.get("user_email"),
                days=args.get("days", 7),
                top=args.get("top", 0),
            )
        
        if tool_name == "get_oncall_schedule":
            return oncall_tools.get_oncall_schedule(
                date=args.get("date"),
                shift=args.get("shift")
            )
        
        if tool_name == "create_sre_group":
            return oncall_tools.create_sre_group(
                oncall_persons=args.get("oncall_persons", []),
                question_summary=args.get("question_summary", ""),
                original_question=args.get("original_question", ""),
                user_id=user_id,
                user_name=user_name
            )
        
        if tool_name == "set_oncall_override":
            return oncall_tools.set_oncall_override(
                date=args.get("date", ""),
                shift=args.get("shift", ""),
                name=args.get("name", ""),
                username=args.get("username", ""),
                open_id=args.get("open_id", ""),
            )
        
        return f"未知工具: {tool_name}"
    
    async def _extract_doc_knowledge(self, doc_id: str, doc_content: str):
        """AI 提炼文档内容为知识点，存入知识库"""
        try:
            extract_prompt = (
                "从以下飞书文档中提炼关键知识点。\n"
                "要求：\n"
                "1. 每条知识点独立、完整、可直接引用\n"
                "2. 去掉无意义的格式文字，只保留有价值的信息\n"
                "3. 每条控制在50字以内\n"
                "4. 严格按 JSON 格式返回\n\n"
                '返回格式：{"title": "文档标题", "domain": "业务域(owner/trading/infra/general)", "points": ["知识点1", "知识点2", ...]}\n\n'
                f"文档内容：\n{doc_content[:3000]}"
            )
            resp = await self.client.messages.create(
                model=CLAUDE_MODEL,
                max_tokens=500,
                messages=[{"role": "user", "content": extract_prompt}],
            )
            text = resp.content[0].text.strip()
            if "{" in text:
                text = text[text.index("{"):text.rindex("}") + 1]
            data = json.loads(text)

            title = data.get("title", "未知文档")
            domain = data.get("domain", "general")
            points = data.get("points", [])

            if points:
                await doc_knowledge.save_points_async(doc_id, title, domain, points)
        except Exception as e:
            logger.warning(f"[AI] 文档知识提炼失败（不影响主流程）: {e}")

    async def _analyze_and_save(self, user_id: str, user_message: str, ai_response: str, messages: list):
        """AI 自主分析对话，决定是否保存/纠正经验 + 提取用户画像"""
        if not memory_manager.ready:
            return
        try:
            recent = messages[-8:] if len(messages) >= 8 else messages
            context_lines = []
            for msg in recent:
                role = "用户" if msg["role"] == "user" else "AI"
                content = msg["content"] if isinstance(msg["content"], str) else str(msg["content"])[:200]
                context_lines.append(f"{role}: {content}")
            context = "\n".join(context_lines)

            existing = memory_manager.search(user_message, top_k=3)
            existing_text = ""
            if existing:
                existing_text = "\n已有相关经验:\n" + "\n".join(
                    f"- 问题: {e['problem']} / 解决: {e['solution']}" for e in existing
                )

            # 当前用户画像
            current_profile = profile_store.get(user_id) if profile_store.ready else {}
            profile_text = ""
            if current_profile:
                profile_text = "\n当前用户画像:\n" + "\n".join(
                    f"- {k}: {v}" for k, v in current_profile.items() if not k.startswith("_")
                )

            analyze_prompt = (
                "分析以下对话，判断是否需要保存/纠正经验，以及是否需要更新用户画像。\n"
                "严格按 JSON 格式返回，不要多余内容：\n\n"
                "情况1 - 无需保存（闲聊/简单问答）:\n"
                '{"action": "none"}\n\n'
                "情况2 - 新经验（经过多步才解决的问题）:\n"
                '{"action": "save", "problem": "问题简述(20字内)", "solution": "解决方案(50字内)", '
                '"category": "insight或general", "confidence": 0.8, "importance": 0.5, "tags": "逗号分隔的标签"}\n\n'
                "情况3 - 纠正旧经验（用户指出AI回答有误并给出正确信息）:\n"
                '{"action": "contradict", "old_problem": "被纠正的原问题", "problem": "正确的问题描述(20字内)", '
                '"solution": "正确答案(50字内)", "category": "correction", "tags": "标签"}\n\n'
                "情况4 - 用户主动告知信息（用户提供了有价值的知识）:\n"
                '{"action": "save", "problem": "信息主题(20字内)", "solution": "具体内容(50字内)", '
                '"category": "user_input", "confidence": 1.0, "importance": 0.8, "tags": "标签"}\n\n'
                "情况5 - 需要更新用户画像（用户提到了个人属性，如预算、角色、偏好等）:\n"
                '{"action": "profile", "fields": {"字段名": "值", ...}}\n'
                "字段名用中文，如：预算、角色、团队、偏好等。新值会覆盖旧值。\n\n"
                "注意：可以同时返回多个操作，用数组包裹：\n"
                '[{"action": "profile", "fields": {"预算": "50w"}}, {"action": "save", ...}]\n'
                "如果只有一个操作，直接返回对象即可。\n\n"
                f"对话上下文:\n{context}\n{existing_text}\n{profile_text}"
            )
            resp = await self.client.messages.create(
                model=CLAUDE_MODEL,
                max_tokens=300,
                messages=[{"role": "user", "content": analyze_prompt}],
            )
            text = resp.content[0].text.strip()

            # 解析返回，支持数组和单对象
            if text.startswith("["):
                actions = json.loads(text)
            elif "{" in text:
                text = text[text.index("{"):text.rindex("}") + 1]
                actions = [json.loads(text)]
            else:
                return

            for data in actions:
                action = data.get("action", "none")
                if action == "save":
                    await memory_manager.save_async(
                        problem=data.get("problem", ""),
                        solution=data.get("solution", ""),
                        category=data.get("category", "general"),
                        confidence=data.get("confidence", 0.8),
                        importance=data.get("importance", 0.5),
                        tags=data.get("tags", ""),
                        source="auto_extract" if data.get("category") != "user_input" else "user_input",
                    )
                elif action == "contradict":
                    await memory_manager.contradict_async(
                        old_problem=data.get("old_problem", data.get("problem", "")),
                        new_problem=data.get("problem", ""),
                        new_solution=data.get("solution", ""),
                        category="correction",
                    )
                elif action == "profile":
                    fields = data.get("fields", {})
                    if fields and profile_store.ready:
                        await profile_store.update_async(user_id, fields)
        except Exception as e:
            logger.warning(f"[AI] 经验分析失败（不影响主流程）: {e}")
    
    def clear_history(self, user_id: str):
        """清空用户会话"""
        self.user_histories.pop(user_id, None)
        self.user_routers.pop(user_id, None)
        self.user_locks.pop(user_id, None)
        self.user_last_active.pop(user_id, None)
        logger.info(f"[AI] 已清空用户 {user_id} 的会话")
    
    def _cleanup_expired(self):
        """清理超时会话"""
        now = time.time()
        expired = [uid for uid, ts in self.user_last_active.items() if now - ts > self.SESSION_TTL]
        for uid in expired:
            self.clear_history(uid)
            logger.info(f"[AI] 用户 {uid} 超时，已自动清理")
    
    async def close(self):
        """关闭连接"""
        await mcp_manager.disconnect()
    
    async def chat(self, user_id: str, user_name: str, user_message: str) -> str:
        """处理用户消息"""
        async with self.user_locks[user_id]:
            return await self._chat_inner(user_id, user_name, user_message)
    
    async def _chat_inner(self, user_id: str, user_name: str, user_message: str) -> str:
        """实际处理逻辑"""
        self.user_last_active[user_id] = time.time()
        self._cleanup_expired()
        
        await self.init_mcp()
        
        messages = self.user_histories[user_id]
        messages.append({"role": "user", "content": user_message})
        router = self.user_routers[user_id]
        
        msg_count_before = len(messages)
        
        for _ in range(10):
            system_prompt = self._build_system_prompt(user_id, user_message)
            tools = router.get_current_tools()
            
            try:
                response = await self.client.messages.create(
                    model=CLAUDE_MODEL,
                    max_tokens=4096,
                    system=system_prompt,
                    messages=messages,
                    tools=tools if tools else None,
                )
            except Exception as e:
                logger.error(f"[AI] 调用失败: {e}")
                return f"AI 调用失败: {str(e)}"
            
            assistant_content = []
            text_response = ""
            tool_uses = []
            
            for block in response.content:
                if block.type == "text":
                    text_response = block.text
                    assistant_content.append({"type": "text", "text": block.text})
                elif block.type == "tool_use":
                    tool_uses.append(block)
                    assistant_content.append({
                        "type": "tool_use", "id": block.id,
                        "name": block.name, "input": block.input
                    })
            
            messages.append({"role": "assistant", "content": assistant_content})
            
            if not tool_uses:
                # 压缩上下文
                msgs_added = len(messages) - msg_count_before
                if msgs_added > 2:
                    logger.info(f"[AI] 压缩上下文: {msgs_added} 条 → 2 条")
                    self._compress_messages(messages, user_message, text_response)
                
                # 保存对话历史（异步）
                asyncio.create_task(history_store.save_async(user_id, user_name, user_message, text_response))
                # 经验分析（异步）
                asyncio.create_task(self._analyze_and_save(user_id, user_message, text_response, list(messages)))
                
                router.cleanup_after_turn()
                self._trim_history(user_id)
                return text_response or "抱歉，我无法回答这个问题。"
            
            # 并发执行工具调用
            async def run_tool(tu):
                logger.info(f"[AI] 调用工具: {tu.name}")
                result = await self._execute_tool(tu.name, tu.input, router, user_id, user_name)
                logger.info(f"[AI] 结果: {str(result)[:100]}...")
                return {
                    "type": "tool_result",
                    "tool_use_id": tu.id,
                    "content": result
                }
            
            tool_results = await asyncio.gather(*[run_tool(tu) for tu in tool_uses])
            
            messages.append({"role": "user", "content": tool_results})
        
        return "处理超时，请稍后重试。"
    
    def _trim_history(self, user_id: str):
        """裁剪历史"""
        messages = self.user_histories[user_id]
        if len(messages) > self.MAX_HISTORY:
            self.user_histories[user_id] = messages[-self.MAX_HISTORY:]
