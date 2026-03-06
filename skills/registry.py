"""
技能注册表 - 渐进式披露

每个技能包含：
- display_name: 显示名称
- description: 一句话描述（注入 system prompt）
- instructions: 详细操作指引（加载后返回）
- source: 工具来源 (local / mcp)
- tools: 本地工具定义
"""

SKILL_REGISTRY = {
    "owner": {
        "display_name": "找人助手",
        "description": "查询模块负责人：交易、行情、社区、期权期货等问题找谁负责",
        "instructions": (
            "当用户问'xxx找谁'、'谁负责xxx'等问题时：\n"
            "1. 先用 search_ticket_knowledge 搜索工单知识库，看历史上类似问题是谁处理的\n"
            "2. 如果工单搜索有结果，直接告诉用户负责人\n"
            "3. 如果工单没命中，再用 fetch-doc 读取负责人清单文档查找\n"
            "4. 如果文档中负责人是 @ou_xxx 格式，用 get-user 查询真名\n"
            "5. 只给最匹配的 2-3 人\n\n"
            "负责人清单 doc_id:\n"
            "- YOfxdRBzwoC2WhxszcOcv978n1d\n"
            "- TKB5wUjRHiChzqkJVmCc1cwJnmb\n"
            "- KMeBwUgqjiY377kjUR3cGB4bnae"
        ),
        "source": "mcp",
        "tools": {
            "search_ticket_knowledge": {
                "summary": "搜索工单知识库，查找历史问题负责人",
                "full_schema": {
                    "name": "search_ticket_knowledge",
                    "description": "搜索工单知识库，根据问题描述匹配历史工单，返回负责人信息",
                    "input_schema": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string", "description": "搜索关键词，如'行情加载'、'强平'、'碎股订单'"},
                            "project": {"type": "string", "description": "业务线过滤：HQ/TRADE_REPORT/FA/TIGER_TRADE/COMMUNITY/OTHER，不传则搜全部"},
                            "top_k": {"type": "integer", "description": "返回数量，默认5条"}
                        },
                        "required": ["query"]
                    }
                }
            }
        }
    },
    "feishu": {
        "display_name": "飞书文档助手",
        "description": "飞书文档读写、搜索、获取用户信息",
        "instructions": (
            "操作飞书文档时：\n"
            "1. 读取文档需要 doc_id，没有就先用 search-doc 搜索\n"
            "2. 搜索时用准确关键词\n"
            "3. 文档中的 @ou_xxx 可用 get-user 查真名\n\n"
            "可用工具：fetch-doc, search-doc, get-user"
        ),
        "source": "mcp",
        "tools": {}
    },
    "kiro": {
        "display_name": "Kiro 权限助手",
        "description": "为同事开通 AWS Kiro IDE 使用权限",
        "instructions": (
            "开通 Kiro 权限流程：\n"
            "1. 从用户消息中提取邮箱\n"
            "2. 验证邮箱格式正确\n"
            "3. 调用 create_kiro_user 开通\n"
            "4. 支持批量开通，多个邮箱用数组传入"
        ),
        "source": "local",
        "tools": {
            "create_kiro_user": {
                "summary": "为用户开通 AWS Kiro 权限",
                "full_schema": {
                    "name": "create_kiro_user",
                    "description": "为用户开通 AWS Kiro 权限，参数 emails 为邮箱数组",
                    "input_schema": {
                        "type": "object",
                        "properties": {
                            "emails": {
                                "type": "array",
                                "items": {"type": "string"},
                                "description": "需要开通权限的邮箱列表"
                            }
                        },
                        "required": ["emails"]
                    }
                }
            }
        }
    },
    "oncall": {
        "display_name": "SRE 值班拉群助手",
        "description": "运维/SRE 问题自动拉群：服务故障、数据库、部署发布、监控告警等",
        "instructions": (
            "需要拉群的情况：服务器/数据库/网络故障、部署发布、监控告警、权限申请等\n"
            "不需要拉群：闲聊、简单问答、非运维问题\n\n"
            "拉群流程：\n"
            "1. 调用 get_oncall_schedule 查询当天值班 SRE\n"
            "2. 调用 create_sre_group 创建群聊，传入值班人员和问题摘要\n"
            "3. 告知用户已拉群\n\n"
            "替班流程：\n"
            "当用户说'今天白班我跟xxx换'、'明天晚班让xxx替我'等：\n"
            "1. 从消息中提取日期、班次、替班人姓名\n"
            "2. 调用 set_oncall_override 设置替班\n"
            "3. 确认替班已设置"
        ),
        "source": "local",
        "tools": {
            "get_oncall_schedule": {
                "summary": "查询当天 SRE 值班人员",
                "full_schema": {
                    "name": "get_oncall_schedule",
                    "description": "查询当天 SRE 值班人员，返回 open_id 和姓名",
                    "input_schema": {
                        "type": "object",
                        "properties": {
                            "date": {"type": "string", "description": "日期 YYYY-MM-DD，默认今天"},
                            "shift": {"type": "string", "enum": ["morning", "evening"], "description": "班次"}
                        }
                    }
                }
            },
            "create_sre_group": {
                "summary": "创建 SRE 协助群聊",
                "full_schema": {
                    "name": "create_sre_group",
                    "description": "创建 SRE 协助群聊，拉入提问者和值班 SRE",
                    "input_schema": {
                        "type": "object",
                        "properties": {
                            "oncall_persons": {
                                "type": "array",
                                "items": {"type": "object", "properties": {"open_id": {"type": "string"}, "name": {"type": "string"}}},
                                "description": "值班人员列表"
                            },
                            "question_summary": {"type": "string", "description": "问题摘要，15字以内"},
                            "original_question": {"type": "string", "description": "用户原始问题"}
                        },
                        "required": ["oncall_persons", "question_summary", "original_question"]
                    }
                }
            },
            "set_oncall_override": {
                "summary": "设置替班覆盖",
                "full_schema": {
                    "name": "set_oncall_override",
                    "description": "设置某天某班次的替班人员，覆盖正常轮转。仅对指定日期生效，不影响其他天。",
                    "input_schema": {
                        "type": "object",
                        "properties": {
                            "date": {"type": "string", "description": "替班日期 YYYY-MM-DD"},
                            "shift": {"type": "string", "enum": ["morning", "evening"], "description": "班次：morning=白班, evening=夜班"},
                            "name": {"type": "string", "description": "替班人姓名"},
                            "username": {"type": "string", "description": "替班人用户名（拼音）"},
                            "open_id": {"type": "string", "description": "替班人飞书 open_id（可选）"}
                        },
                        "required": ["date", "shift", "name"]
                    }
                }
            }
        }
    },
    "kiro_credits": {
        "display_name": "Kiro 使用量查询",
        "description": "查询 Kiro Credits 使用量：个人用量、排行榜、指定同事的用量",
        "instructions": (
            "查询 Kiro Credits 使用量：\n"
            "1. 用户问自己的用量 → 传 user_email（从上下文获取用户邮箱）\n"
            "2. 用户问排行榜 → 传 top=10（或用户指定的数量）\n"
            "3. 用户问某人的用量 → 传那个人的 user_email\n"
            "4. 默认查最近 7 天，用户可指定 days\n"
            "5. 用户问排名 → 传 user_email，返回中包含排名信息\n"
            "6. 如果只有用户名没有完整邮箱，直接传用户名即可，工具会自动补全公司邮箱后缀\n"
            "7. 必须先调用工具再回复，不要自己猜测结果"
        ),
        "source": "local",
        "tools": {
            "query_kiro_credits": {
                "summary": "查询 Kiro Credits 使用量和排行",
                "full_schema": {
                    "name": "query_kiro_credits",
                    "description": "查询 Kiro Credits 使用量。可查个人用量、排行榜、指定用户用量。",
                    "input_schema": {
                        "type": "object",
                        "properties": {
                            "user_email": {
                                "type": "string",
                                "description": "用户邮箱，查指定用户时传入。查排行榜时不传。"
                            },
                            "days": {
                                "type": "integer",
                                "description": "统计天数，默认7天"
                            },
                            "top": {
                                "type": "integer",
                                "description": "排行榜显示前N名，默认0表示全部"
                            }
                        }
                    }
                }
            }
        }
    },
    "knowledge": {
        "display_name": "知识库搜索",
        "description": "搜索文档知识库和工单知识库：查找负责人、历史问题解决方案、技术文档知识",
        "instructions": (
            "当需要查找文档知识或工单信息时使用：\n"
            "1. search_doc_knowledge: 搜索从飞书文档提炼的知识点\n"
            "2. 构造精准的搜索关键词，比如用户问'行情问题找谁'，搜索词用'行情'\n"
            "3. 可以通过 domain 过滤业务域：owner/trading/infra/general"
        ),
        "source": "local",
        "tools": {
            "search_doc_knowledge": {
                "summary": "搜索文档知识库",
                "full_schema": {
                    "name": "search_doc_knowledge",
                    "description": "搜索从飞书文档提炼的知识点，可按业务域过滤",
                    "input_schema": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string", "description": "搜索关键词"},
                            "domain": {"type": "string", "description": "业务域过滤：owner/trading/infra/general，不传则搜全部"},
                            "top_k": {"type": "integer", "description": "返回数量，默认5条"}
                        },
                        "required": ["query"]
                    }
                }
            }
        }
    },
    "history": {
        "display_name": "历史对话助手",
        "description": "查询历史对话记录：之前聊过什么、上次说的xxx、最近的对话",
        "instructions": (
            "当用户想回顾历史对话时使用：\n"
            "- search_chat_history: 按关键词搜索历史对话\n"
            "- get_recent_history: 获取最近的对话记录"
        ),
        "source": "local",
        "tools": {
            "search_chat_history": {
                "summary": "按关键词搜索历史对话",
                "full_schema": {
                    "name": "search_chat_history",
                    "description": "搜索用户的历史对话记录",
                    "input_schema": {
                        "type": "object",
                        "properties": {
                            "query": {"type": "string", "description": "搜索关键词"},
                            "limit": {"type": "integer", "description": "返回数量，默认5条"}
                        },
                        "required": ["query"]
                    }
                }
            },
            "get_recent_history": {
                "summary": "获取最近的对话记录",
                "full_schema": {
                    "name": "get_recent_history",
                    "description": "获取用户最近的对话记录",
                    "input_schema": {
                        "type": "object",
                        "properties": {
                            "limit": {"type": "integer", "description": "返回数量，默认10条"}
                        }
                    }
                }
            }
        }
    }
}


def build_skills_metadata() -> str:
    """构建注入 system prompt 的技能元数据"""
    lines = ["<available_skills>"]
    for name, skill in SKILL_REGISTRY.items():
        lines.append(f"  <skill>")
        lines.append(f"    <name>{name}</name>")
        lines.append(f"    <description>{skill['description']}</description>")
        lines.append(f"  </skill>")
    lines.append("</available_skills>")
    return "\n".join(lines)


def register_mcp_tools(mcp_tools: list):
    """将 MCP 工具注册到对应技能（mcp 类型的技能共享这些工具）"""
    from feishu_bot_simple.core.config import ENABLED_MCP_TOOLS
    
    for skill in SKILL_REGISTRY.values():
        if skill["source"] != "mcp":
            continue
        for tool in mcp_tools:
            if tool.name not in ENABLED_MCP_TOOLS:
                continue
            skill["tools"][tool.name] = {
                "summary": (tool.description or "")[:100],
                "full_schema": {
                    "name": tool.name,
                    "description": tool.description or "",
                    "input_schema": tool.inputSchema
                }
            }
