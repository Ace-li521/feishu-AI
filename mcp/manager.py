"""MCP 管理器 - 单例模式"""
from contextlib import AsyncExitStack
from mcp import ClientSession
from mcp.client.streamable_http import streamablehttp_client
from feishu_bot_simple.core.logger import logger
from feishu_bot_simple.core.config import ENABLED_MCP_TOOLS


class MCPManager:
    """MCP 连接管理"""
    
    _instance = None
    
    @classmethod
    def get_instance(cls) -> "MCPManager":
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance
    
    def __init__(self):
        self._session = None
        self._exit_stack = None
        self._connected = False
        self._tools_cache = []
    
    @property
    def connected(self) -> bool:
        return self._connected
    
    async def connect(self, url: str) -> bool:
        """连接 MCP 服务器"""
        if self._connected:
            return True
        
        try:
            self._exit_stack = AsyncExitStack()
            read, write, _ = await self._exit_stack.enter_async_context(
                streamablehttp_client(url)
            )
            self._session = await self._exit_stack.enter_async_context(
                ClientSession(read, write)
            )
            await self._session.initialize()
            
            # 获取工具列表
            response = await self._session.list_tools()
            self._tools_cache = [t for t in response.tools if t.name in ENABLED_MCP_TOOLS]
            
            self._connected = True
            logger.info(f"[MCP] 已连接，工具: {[t.name for t in self._tools_cache]}")
            return True
        except Exception as e:
            logger.error(f"[MCP] 连接失败: {e}")
            return False
    
    async def disconnect(self):
        """断开连接"""
        if self._exit_stack:
            await self._exit_stack.aclose()
        self._connected = False
        self._session = None
        logger.info("[MCP] 已断开")
    
    def get_tools(self) -> list:
        """获取 MCP 工具列表（用于注册到技能）"""
        return self._tools_cache
    
    async def call_tool(self, tool_name: str, arguments: dict) -> str:
        """执行 MCP 工具"""
        if not self._connected or not self._session:
            return "MCP 未连接"
        
        try:
            result = await self._session.call_tool(tool_name, arguments)
            if hasattr(result, 'content'):
                if isinstance(result.content, list):
                    return "\n".join(str(c.text if hasattr(c, 'text') else c) for c in result.content)
                return str(result.content)
            return str(result)
        except Exception as e:
            logger.error(f"[MCP] 调用失败: {e}")
            return f"工具调用失败: {e}"


mcp_manager = MCPManager.get_instance()
