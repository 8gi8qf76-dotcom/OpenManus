"""
Temporary disabled version of browser_use_tool to avoid import issues
"""
from typing import Optional
from app.tool.base import BaseTool, ToolResult


class BrowserUseTool(BaseTool):
    name: str = "browser_use"
    description: str = "Browser automation tool (currently disabled due to dependency issues)"
    parameters: dict = {
        "type": "object",
        "properties": {
            "action": {
                "type": "string",
                "description": "Browser action (currently disabled)"
            }
        },
        "required": ["action"]
    }

    async def execute(self, **kwargs) -> ToolResult:
        return ToolResult(
            error="Browser automation tool is currently disabled due to dependency conflicts. Please use alternative methods for web browsing tasks."
        )