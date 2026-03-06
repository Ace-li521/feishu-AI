"""
飞书 Bot - 单 Agent + 渐进式披露 + 记忆系统

启动：python -m feishu_bot_simple.main
"""
import asyncio
import threading
import lark_oapi as lark

from feishu_bot_simple.core.config import APP_ID, APP_SECRET, SCHEDULE_PATH
from feishu_bot_simple.core.logger import logger
from feishu_bot_simple.core.history_store import history_store
from feishu_bot_simple.ai import AIClient
from feishu_bot_simple.feishu import FeishuAPI, MessageHandler
from feishu_bot_simple.schedule import ScheduleManager
from feishu_bot_simple.memory import memory_manager, profile_store, doc_knowledge, ticket_knowledge
from feishu_bot_simple.tools import oncall_tools, kiro_credits_service


MEMORY_DIR = "./memory_data"


async def main():
    logger.info("=" * 50)
    logger.info("🚀 飞书 Bot 启动中...")
    logger.info("   架构: 单 Agent + 渐进式披露 + 记忆系统")
    logger.info("=" * 50)
    
    main_loop = asyncio.get_event_loop()
    
    # 初始化飞书客户端
    lark_client = lark.Client.builder() \
        .app_id(APP_ID) \
        .app_secret(APP_SECRET) \
        .log_level(lark.LogLevel.INFO) \
        .build()
    logger.info("✅ 飞书客户端已创建")
    
    # 初始化记忆系统
    memory_manager.init(MEMORY_DIR)
    history_store.init(MEMORY_DIR)
    profile_store.init(MEMORY_DIR)
    doc_knowledge.init(MEMORY_DIR)
    ticket_knowledge.init(MEMORY_DIR)
    logger.info(f"✅ 记忆系统已初始化 (经验: {memory_manager.count()}, 对话: {history_store.count()}, 画像: {profile_store.count()}, 知识: {doc_knowledge.count()}, 工单: {ticket_knowledge.count()})")
    
    # 初始化依赖
    feishu_api = FeishuAPI(lark_client)
    schedule_mgr = ScheduleManager(SCHEDULE_PATH)
    oncall_tools.set_deps(schedule_manager=schedule_mgr, feishu_api=feishu_api)
    kiro_credits_service.init()
    logger.info("✅ 依赖组件已初始化")
    
    # 初始化 AI 客户端
    ai_client = AIClient()
    logger.info("✅ AI 客户端已创建（MCP 将在首次使用时连接）")
    
    # 初始化消息处理器
    handler = MessageHandler(lark_client, ai_client, main_loop)
    
    # WebSocket 长连接
    event_handler = lark.EventDispatcherHandler.builder("", "") \
        .register_p2_im_message_receive_v1(handler.handle) \
        .build()
    
    ws_client = lark.ws.Client(
        APP_ID, APP_SECRET,
        event_handler=event_handler,
        log_level=lark.LogLevel.INFO
    )
    
    logger.info("✅ 机器人已启动，等待消息...")
    logger.info("   技能: owner | feishu | kiro | kiro_credits | oncall")
    logger.info("   输入 '清空' 可重置对话历史")
    logger.info("=" * 50)
    
    threading.Thread(target=ws_client.start, daemon=True).start()
    
    try:
        while True:
            await asyncio.sleep(1)
    except KeyboardInterrupt:
        logger.info("\n正在关闭...")
        await ai_client.close()


if __name__ == "__main__":
    asyncio.run(main())
