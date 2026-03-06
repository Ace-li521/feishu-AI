"""
技能路由器 - 渐进式披露核心

流程：
1. 初始只给 AI 一个 skills 工具
2. AI 调用 skills(load, "xxx") 后加载该技能的工具
3. 对话结束后清理
"""
from feishu_bot_simple.skills.registry import SKILL_REGISTRY
from feishu_bot_simple.core.logger import logger


# 渐进式披露入口工具
SKILLS_TOOL = {
    "name": "skills",
    "description": "加载技能的工具。调用后返回操作指引，并自动加载该技能的所有工具供你直接调用。",
    "input_schema": {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "enum": ["load"],
                "description": "操作类型，目前只支持 load"
            },
            "name": {
                "type": "string",
                "description": "技能名称：owner/feishu/kiro/oncall/history"
            }
        },
        "required": ["action", "name"]
    }
}


class SkillRouter:
    """技能路由器 - 管理渐进式披露"""
    
    def __init__(self):
        self.loaded_skills = {}   # {skill_name: skill_info}
        self.loaded_tools = {}    # {tool_name: full_schema}
    
    def get_current_tools(self) -> list:
        """获取当前可用工具（skills 工具 + 已加载的工具）"""
        tools = [SKILLS_TOOL]
        tools.extend(self.loaded_tools.values())
        return tools
    
    def handle(self, args: dict) -> str:
        """处理 skills 工具调用"""
        action = args.get("action")
        skill_name = args.get("name")
        
        if action != "load":
            return f"未知操作: {action}，请使用 load"
        
        if skill_name not in SKILL_REGISTRY:
            available = ", ".join(SKILL_REGISTRY.keys())
            return f"未知技能: {skill_name}。可用: {available}"
        
        skill = SKILL_REGISTRY[skill_name]
        
        # 记录已加载的技能
        self.loaded_skills[skill_name] = skill
        
        # 加载该技能的所有工具
        for tool_name, tool_info in skill["tools"].items():
            self.loaded_tools[tool_name] = tool_info["full_schema"]
        
        # 构建返回信息
        tool_list = "\n".join(
            f"  - {tname}: {tinfo['summary']}"
            for tname, tinfo in skill["tools"].items()
        ) or "  (无工具)"
        
        loaded_count = len(skill["tools"])
        logger.info(f"[Skill] 加载: {skill_name} ({loaded_count}个工具)")
        
        return (
            f"✅ 已加载 [{skill['display_name']}]\n\n"
            f"--- 操作指引 ---\n{skill['instructions']}\n\n"
            f"--- 已加载工具({loaded_count}个) ---\n{tool_list}\n\n"
            f"你现在可以直接调用上述工具了。"
        )
    
    def build_extra_system_prompt(self) -> str:
        """构建已加载技能的额外指令（可选）"""
        if not self.loaded_skills:
            return ""
        parts = []
        for name, skill in self.loaded_skills.items():
            parts.append(f"\n--- [{skill['display_name']}] 已加载 ---")
        return "\n".join(parts)
    
    def get_tool_source(self, tool_name: str) -> str:
        """判断工具来源"""
        if tool_name == "skills":
            return "router"
        
        for skill in SKILL_REGISTRY.values():
            if tool_name in skill["tools"]:
                return skill.get("source", "local")
        
        return "unknown"
    
    def cleanup_after_turn(self):
        """每轮对话结束后清理（渐进式披露核心）"""
        if self.loaded_tools:
            logger.info(f"[Skill] 卸载工具: {list(self.loaded_tools.keys())}")
            self.loaded_tools.clear()
            self.loaded_skills.clear()
