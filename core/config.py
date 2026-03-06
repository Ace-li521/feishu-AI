"""配置管理"""
import os

# 飞书应用
APP_ID = ""
APP_SECRET = ""

# Claude AI  这里使用公司网关，你可以用你自己的token
CLAUDE_API_KEY = ""
CLAUDE_BASE_URL = ""
CLAUDE_MODEL = ""

# 飞书 MCP 服务器
FEISHU_MCP_URL = ""

# AWS Identity Store
IDENTITY_STORE_ID = ''
GROUP_NAME = ''

# 值班表路径，schedule填写你自己的值班情况
SCHEDULE_PATH = os.path.join(os.path.dirname(os.path.dirname(__file__)), "schedule", "schedule.json")

# 因为飞书反馈的工具太多，所以之用自己需要的
ENABLED_MCP_TOOLS = {"fetch-doc", "search-doc", "get-user"}

# System Prompt
BASE_SYSTEM_PROMPT = '''写你自己的提示提，他会自动注入系统提示词，长期存在'''
