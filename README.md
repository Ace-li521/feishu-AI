# Feishu Bot Simple

基于飞书 WebSocket 长连接的企业 IT 智能助手，采用单 Agent + 渐进式技能披露架构，集成多层记忆系统。

## 架构概览

```
用户 (飞书) ──WebSocket──▶ MessageHandler ──▶ AIClient ──▶ Claude API
                                                │
                          ┌─────────────────────┼─────────────────────┐
                          ▼                     ▼                     ▼
                    SkillRouter            Memory System          MCP Manager
                    (渐进式披露)          (多层记忆)            (飞书文档)
                          │                     │
                    ┌─────┴─────┐         ┌─────┴─────┐
                    ▼           ▼         ▼           ▼
               本地工具      MCP工具   ChromaDB     JSON文件
```

## 核心设计理念

### 渐进式技能披露 (Progressive Skill Disclosure)

AI 初始只有一个 `skills` 元工具。需要某个能力时，调用 `skills(action="load", name="xxx")` 动态加载对应技能的工具集。对话结束后自动卸载，保持上下文精简。

### 多层记忆系统

| 层级 | 存储 | 注入方式 | 说明 |
|------|------|----------|------|
| L1 经验库 | ChromaDB | 预注入 system prompt | AI 自动提炼对话中的经验，带权重衰减 |
| L2 用户画像 | JSON 文件 | 预注入 system prompt | 用户属性（角色、偏好等），新值覆盖旧值 |
| L3 文档知识库 | ChromaDB | 工具按需检索 | 从飞书文档提炼的知识点 |
| L4 工单知识库 | ChromaDB | 工具按需检索 | 历史工单数据，用于查找负责人 |
| L5 对话历史 | ChromaDB | 工具按需检索 | 用户历史对话，支持语义搜索 |

## 目录结构

```
feishu_bot_simple/
├── main.py                  # 入口：初始化所有组件，启动 WebSocket
├── requirements.txt         # 依赖
├── bot.log                  # 运行日志
│
├── core/                    # 核心基础设施
│   ├── config.py            #   配置项：API Key、模型、System Prompt
│   ├── logger.py            #   日志配置（文件 + 控制台）
│   └── history_store.py     #   对话历史向量存储（ChromaDB）
│
├── ai/                      # AI 引擎
│   └── client.py            #   AIClient：对话主循环、工具调度、记忆注入
│
├── skills/                  # 渐进式技能系统
│   ├── registry.py          #   技能注册表：所有技能和工具的定义
│   └── router.py            #   技能路由器：动态加载/卸载工具
│
├── tools/                   # 本地工具实现
│   ├── local_tools.py       #   Kiro 权限开通、SRE 值班查询/拉群/替班
│   └── kiro_credits.py      #   Kiro Credits 使用量查询（S3 同步）
│
├── feishu/                  # 飞书接入层
│   ├── api.py               #   飞书 API 封装（创建群聊、发消息）
│   └── handler.py           #   消息处理器（去重、解析、异步分发）
│
├── mcp/                     # MCP 协议层
│   └── manager.py           #   MCP 连接管理（飞书文档工具）
│
├── memory/                  # 记忆系统
│   ├── manager.py           #   经验记忆管理器（权重、衰减、纠正）
│   ├── profile_store.py     #   用户画像存储（结构化 KV）
│   ├── doc_knowledge.py     #   文档知识库（飞书文档提炼）
│   └── ticket_knowledge.py  #   工单知识库（历史工单导入）
│
├── schedule/                # 值班管理
│   ├── manager.py           #   值班表管理器（工作日轮转 + 替班覆盖）
│   └── schedule.json        #   值班排班数据
│
├── scripts/                 # 脚本工具
│   └── import_tickets.py    #   工单数据批量导入脚本
│
└── cache/                   # 运行时缓存（自动生成）
    ├── credits_csv/         #   S3 同步的 Kiro Credits CSV 文件
    └── user_names.csv       #   用户名映射缓存
```

## 模块详解

### `main.py` — 启动入口

程序入口，按顺序初始化所有组件：

1. 创建飞书 Lark 客户端（WebSocket 长连接）
2. 初始化记忆系统（ChromaDB 持久化到 `./memory_data`）
3. 初始化值班表管理器、飞书 API、Kiro Credits 服务
4. 创建 AIClient（MCP 延迟到首次使用时连接）
5. 启动 WebSocket 监听飞书消息

```bash
python -m feishu_bot_simple.main
```

---

### `core/` — 核心基础设施

#### `config.py`

集中管理所有配置项：

- 飞书应用凭证（APP_ID / APP_SECRET）
- Claude API 配置（Key / Base URL / Model）
- 飞书 MCP 服务器地址
- AWS Identity Store ID
- MCP 工具白名单
- System Prompt（包含技能使用指引、找负责人流程、常用 doc_id）

#### `logger.py`

统一日志配置，同时输出到 `bot.log` 文件和控制台，格式：`时间 [级别] 消息`。

#### `history_store.py`

基于 ChromaDB 的对话历史存储：

- 每轮对话异步保存（user_message + ai_response）
- 按 user_id 隔离，用户只能搜自己的历史
- 支持语义搜索（`search`）和时间排序（`get_recent`）
- AI 通过 `search_chat_history` / `get_recent_history` 工具按需检索

---

### `ai/client.py` — AI 引擎

核心类 `AIClient`，负责整个对话生命周期：

#### 对话主循环 (`_chat_inner`)

```
用户消息 → 构建 system prompt → 调用 Claude API → 解析响应
                                                      │
                                              有工具调用？
                                              ├── 是 → 并发执行工具 → 拼装结果 → 再次调用 Claude
                                              └── 否 → 返回文本 → 压缩上下文 → 异步保存历史/分析经验
```

- 最多 10 轮工具调用循环
- 工具调用支持并发（`asyncio.gather`）
- 多轮工具调用后自动压缩消息历史为 1 轮问答

#### System Prompt 构建 (`_build_system_prompt`)

每次调用动态组装：

1. `BASE_SYSTEM_PROMPT`（基础指令）
2. 当前时间注入（解决 LLM 不知道今天日期的问题）
3. 技能元数据（`<available_skills>` 列表）
4. 已加载技能的额外指令
5. 用户画像（L2，预注入）
6. 相关历史经验（L1，按语义匹配预注入）

#### 工具调度 (`_execute_tool`)

路由优先级：

1. `skills` → 渐进式披露入口（SkillRouter）
2. `search_chat_history` / `get_recent_history` → 对话历史
3. `search_doc_knowledge` / `search_ticket_knowledge` → 本地知识库（优先匹配，因为可能挂在 MCP 类型技能下）
4. MCP 工具 → 通过 MCPManager 调用飞书 API
5. 本地工具 → `create_kiro_user` / `query_kiro_credits` / `get_oncall_schedule` / `create_sre_group` / `set_oncall_override`

#### 自动经验提炼 (`_analyze_and_save`)

每轮对话结束后异步分析，AI 自主决定：

- `none` — 闲聊，不保存
- `save` — 新经验（多步解决的问题、用户主动告知的信息）
- `contradict` — 纠正旧经验（用户指出错误）
- `profile` — 更新用户画像

#### 文档知识提炼 (`_extract_doc_knowledge`)

当 `fetch-doc` 返回文档内容后，异步调用 Claude 提炼知识点存入向量库，下次类似问题直接检索。

---

### `skills/` — 渐进式技能系统

#### `registry.py` — 技能注册表

定义所有技能及其工具，每个技能包含：

| 字段 | 说明 |
|------|------|
| `display_name` | 显示名称 |
| `description` | 一句话描述（注入 system prompt 供 AI 判断何时加载） |
| `instructions` | 详细操作指引（加载后返回给 AI） |
| `source` | 工具来源：`local`（本地实现）/ `mcp`（MCP 服务器） |
| `tools` | 工具定义（name、description、input_schema） |

已注册技能：

| 技能名 | 类型 | 工具 | 用途 |
|--------|------|------|------|
| `owner` | mcp + local | `search_ticket_knowledge`, `fetch-doc`, `search-doc`, `get-user` | 查找模块负责人 |
| `feishu` | mcp | `fetch-doc`, `search-doc`, `get-user` | 飞书文档操作 |
| `kiro` | local | `create_kiro_user` | 开通 Kiro 权限 |
| `kiro_credits` | local | `query_kiro_credits` | 查询 Kiro 使用量 |
| `oncall` | local | `get_oncall_schedule`, `create_sre_group`, `set_oncall_override` | SRE 值班查询/拉群/替班 |
| `knowledge` | local | `search_doc_knowledge` | 文档知识库搜索 |
| `history` | local | `search_chat_history`, `get_recent_history` | 历史对话查询 |

MCP 工具在启动时通过 `register_mcp_tools()` 动态注册到 `mcp` 类型的技能中。

#### `router.py` — 技能路由器

每个用户独立一个 `SkillRouter` 实例：

- `get_current_tools()` — 返回 `skills` 元工具 + 已加载技能的工具
- `handle()` — 处理 `skills(load, "xxx")` 调用，返回操作指引
- `cleanup_after_turn()` — 对话结束后卸载所有已加载工具
- `get_tool_source()` — 判断工具来源（router / mcp / local）

---

### `tools/` — 本地工具实现

#### `local_tools.py`

**Kiro 权限开通 (`create_kiro_user`)**

通过 AWS IAM Identity Center API：
1. 从邮箱解析姓名（拼音拆分姓/名）
2. 创建用户（已存在则获取 ID）
3. 加入指定用户组

**SRE 值班工具 (`OncallTools`)**

- `get_oncall_schedule` — 查询值班人员（支持指定日期和班次）
- `create_sre_group` — 创建飞书群聊，拉入提问者和值班 SRE
- `set_oncall_override` — 设置替班覆盖（写入 schedule.json 的 overrides）

#### `kiro_credits.py`

Kiro Credits 使用量查询服务：

- 启动时后台线程从 S3 同步 CSV 到本地 `cache/credits_csv/`
- 每 6 小时自动刷新
- 用户名通过 AWS Identity Center API 解析，缓存到 `cache/user_names.csv`
- 支持查询：个人用量、排行榜、指定用户用量
- S3 数据有 1 天延迟，自动从昨天开始计算

---

### `feishu/` — 飞书接入层

#### `api.py`

飞书 API 封装：

- `create_group_and_notify()` — 创建群聊 + 发送问题通知（用于 SRE 拉群）

#### `handler.py`

消息处理器：

- LRU 缓存消息去重（容量 1000）
- 解析消息内容，去除 @mention
- 支持 "清空" 命令重置对话历史
- 通过飞书 Contact API 获取用户姓名
- 异步分发到 AIClient 处理

---

### `mcp/` — MCP 协议层

#### `manager.py`

MCP (Model Context Protocol) 连接管理：

- 单例模式，延迟连接（首次使用时初始化）
- 通过 Streamable HTTP 协议连接飞书 MCP 服务器
- 工具白名单过滤（`ENABLED_MCP_TOOLS`）
- 提供 `call_tool()` 方法供 AIClient 调用

当前接入的 MCP 工具：
- `fetch-doc` — 读取飞书文档内容
- `search-doc` — 搜索飞书文档
- `get-user` — 查询飞书用户信息

---

### `memory/` — 记忆系统

#### `manager.py` — 经验记忆管理器

借鉴 OpenClaw/Memelord 记忆架构的经验库：

- **分类权重**：`correction`(1.5) > `user_input`(1.2) > `insight`(1.0) > `general`(0.8)
- **时间衰减**：每天衰减 0.5%（`DECAY_RATE = 0.995`）
- **有效权重**：`语义相似度 × 基础权重 × 时间衰减 × 置信度`
- **反馈机制**：`report_useful` 提升权重 10%，`report_useless` 降低 20%
- **纠正机制**：`contradict` 删除旧错误记忆，保存正确版本（置信度 1.0）
- 支持从 JSON 文件批量导入

#### `profile_store.py` — 用户画像

结构化 KV 存储，JSON 文件持久化：

- 按 user_id 隔离
- 新值覆盖旧值，不会冲突
- AI 自动从对话中提取用户属性（角色、团队、偏好等）
- 预注入 system prompt，优先级最高

#### `doc_knowledge.py` — 文档知识库

从飞书文档提炼的知识点：

- AI 调用 `fetch-doc` 后自动提炼知识点存入
- 同一文档重复提炼时先删后存（去重）
- 按 domain 分类：owner / trading / infra / general
- 通过 `search_doc_knowledge` 工具按需检索

#### `ticket_knowledge.py` — 工单知识库

历史工单数据，用于查找问题负责人：

- 向量文档 = `subject + tags`（不存 content，太长且含 HTML）
- 元数据：ticket_id, project, category, subject, assignee_userid, assignee_name, status, open_date
- 相似度阈值 0.6，过滤不相关结果
- 通过 `search_ticket_knowledge` 工具按需检索
- 支持按 project 过滤

---

### `schedule/` — 值班管理

#### `manager.py` — 值班表管理器

工作日轮转排班：

- 7 组人员，每组白班 + 夜班
- 仅工作日轮转（周一到周五），周末跳过
- 从 `rotation_start` 日期开始计算组索引
- **替班覆盖**：`overrides` 按日期 + 班次覆盖，仅对指定日期生效

#### `schedule.json` — 排班数据

```json
{
  "rotation_start": "2026-02-26",
  "overrides": {},
  "groups": [
    {
      "morning": {"name": "姓名", "username": "拼音", "open_id": "ou_xxx"},
      "evening": {"name": "姓名", "username": "拼音", "open_id": "ou_xxx"}
    }
  ],
  "shifts": {
    "morning": {"start": 10, "end": 20},
    "evening": {"start": 20, "end": 24}
  }
}
```

---

### `scripts/` — 脚本工具

#### `import_tickets.py`

工单数据批量导入脚本：

```bash
python -m feishu_bot_simple.scripts.import_tickets \
    --tickets 工单数据/元数据/ \
    --users 工单数据/负责人映射表/
```

- 从 CSV 文件加载工单元数据和负责人映射表
- 通过 `fs_userid` 字段关联工单负责人和真实姓名
- 全量导入（先清空旧数据）
- 跳过草稿状态工单和无标题工单
- 自动去重（按 ticket_id）

---

## 消息处理流程

```
1. 用户在飞书发送消息
2. WebSocket 接收 → MessageHandler.handle()
3. 消息去重 → 解析文本 → 获取用户姓名
4. 异步调用 AIClient.chat(user_id, user_name, message)
5. 构建 system prompt（基础指令 + 当前时间 + 技能列表 + 用户画像 + 相关经验）
6. 调用 Claude API
7. 如果有工具调用：
   a. 并发执行所有工具
   b. 拼装结果，再次调用 Claude
   c. 重复直到无工具调用（最多 10 轮）
8. 返回文本响应 → 回复飞书消息
9. 异步任务：
   - 保存对话历史到 ChromaDB
   - AI 分析对话，决定是否保存经验/更新画像
```

## 依赖

| 包 | 用途 |
|----|------|
| `anthropic` | Claude API 客户端 |
| `lark-oapi` | 飞书开放平台 SDK |
| `mcp` | Model Context Protocol 客户端 |
| `boto3` | AWS SDK（IAM Identity Center、S3） |
| `chromadb` | 向量数据库（记忆系统） |

## 环境要求

- Python 3.10+
- AWS 凭证配置（用于 Kiro 权限管理和 Credits 查询）
- 飞书应用凭证（APP_ID / APP_SECRET）
- Claude API 访问权限

## 快速启动

```bash
# 安装依赖
pip install -r requirements.txt

# 导入工单数据（可选）
python -m feishu_bot_simple.scripts.import_tickets \
    --tickets 工单数据/元数据/ \
    --users 工单数据/负责人映射表/

# 启动机器人
python -m feishu_bot_simple.main
```
