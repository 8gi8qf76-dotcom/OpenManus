#!/usr/bin/env python3
"""
OpenManus Web GUI - Standalone Version
A web interface for interacting with OpenManus AI agents
This version runs the original scripts as subprocesses to avoid import issues
"""

import asyncio
import json
import os
import subprocess
import tomllib
from pathlib import Path
from typing import Dict, List, Optional, Any
import uuid
from datetime import datetime
import tempfile
import shutil

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from fastapi.responses import HTMLResponse, FileResponse
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
import uvicorn


# Pydantic models for API requests/responses
class ChatMessage(BaseModel):
    role: str  # "user" or "assistant"
    content: str
    timestamp: str


class ChatRequest(BaseModel):
    message: str
    agent_type: str = "manus"  # "manus", "mcp", "flow"
    session_id: Optional[str] = None


class ConfigUpdateRequest(BaseModel):
    config_data: Dict[str, Any]


class CreateSessionRequest(BaseModel):
    agent_type: str = "manus"


class AgentSession:
    """Manages an agent session"""
    def __init__(self, session_id: str, agent_type: str):
        self.session_id = session_id
        self.agent_type = agent_type
        self.messages: List[ChatMessage] = []
        self.created_at = datetime.now()
        self.last_activity = datetime.now()
        self.process = None

    async def send_message(self, message: str) -> str:
        """Send message to agent and get response"""
        self.last_activity = datetime.now()
        
        # Add user message
        user_msg = ChatMessage(
            role="user",
            content=message,
            timestamp=datetime.now().isoformat()
        )
        self.messages.append(user_msg)
        
        try:
            # Create a temporary file for input if needed
            temp_input = None
            
            # Run the appropriate OpenManus script
            if self.agent_type == "manus":
                cmd = ["python", "main.py", "--prompt", message]
            elif self.agent_type == "mcp":
                cmd = ["python", "run_mcp.py", "--prompt", message]
            elif self.agent_type == "flow":
                # For flow agent, we need to provide input via stdin
                cmd = ["python", "run_flow.py"]
                temp_input = message
            else:
                response = f"Unknown agent type: {self.agent_type}"
                assistant_msg = ChatMessage(
                    role="assistant",
                    content=response,
                    timestamp=datetime.now().isoformat()
                )
                self.messages.append(assistant_msg)
                return response
            
            # Run the command and capture output
            if temp_input:
                process = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    cwd=Path(__file__).parent
                )
                stdout, stderr = await asyncio.wait_for(
                    process.communicate(input=temp_input.encode()),
                    timeout=300  # 5 minute timeout
                )
            else:
                process = await asyncio.create_subprocess_exec(
                    *cmd,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                    cwd=Path(__file__).parent
                )
                stdout, stderr = await asyncio.wait_for(
                    process.communicate(),
                    timeout=300  # 5 minute timeout
                )
            
            # Process the response
            if stdout:
                response = stdout.decode().strip()
            elif stderr:
                response = f"Error: {stderr.decode().strip()}"
            else:
                response = "Agent completed the task successfully."
            
            # Clean up the response - remove excessive logging
            lines = response.split('\n')
            cleaned_lines = []
            for line in lines:
                # Skip common log patterns
                if any(pattern in line.lower() for pattern in [
                    'warning', 'info:', 'debug:', 'processing your request',
                    'request processing completed', 'operation interrupted'
                ]):
                    continue
                cleaned_lines.append(line)
            
            response = '\n'.join(cleaned_lines).strip()
            if not response:
                response = "Task completed successfully."
            
            # Add assistant response
            assistant_msg = ChatMessage(
                role="assistant", 
                content=response,
                timestamp=datetime.now().isoformat()
            )
            self.messages.append(assistant_msg)
            
            return response
            
        except asyncio.TimeoutError:
            error_msg = "Request timed out after 5 minutes."
            assistant_msg = ChatMessage(
                role="assistant",
                content=error_msg,
                timestamp=datetime.now().isoformat()
            )
            self.messages.append(assistant_msg)
            return error_msg
        except Exception as e:
            error_msg = f"Error: {str(e)}"
            assistant_msg = ChatMessage(
                role="assistant",
                content=error_msg,
                timestamp=datetime.now().isoformat()
            )
            self.messages.append(assistant_msg)
            return error_msg


# Global session manager
class SessionManager:
    def __init__(self):
        self.sessions: Dict[str, AgentSession] = {}
        self.websockets: Dict[str, WebSocket] = {}

    def create_session(self, agent_type: str = "manus") -> str:
        session_id = str(uuid.uuid4())
        self.sessions[session_id] = AgentSession(session_id, agent_type)
        return session_id

    def get_session(self, session_id: str) -> Optional[AgentSession]:
        return self.sessions.get(session_id)

    async def cleanup_session(self, session_id: str):
        if session_id in self.sessions:
            session = self.sessions[session_id]
            if session.process:
                try:
                    session.process.terminate()
                    await session.process.wait()
                except:
                    pass
            del self.sessions[session_id]
        if session_id in self.websockets:
            del self.websockets[session_id]

    def add_websocket(self, session_id: str, websocket: WebSocket):
        self.websockets[session_id] = websocket

    def remove_websocket(self, session_id: str):
        if session_id in self.websockets:
            del self.websockets[session_id]


# Initialize FastAPI app
app = FastAPI(title="OpenManus Web GUI", description="Web interface for OpenManus AI agents")

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Global session manager
session_manager = SessionManager()

# Create static files directory
static_dir = Path(__file__).parent / "static"
static_dir.mkdir(exist_ok=True)


@app.get("/", response_class=HTMLResponse)
async def get_index():
    """Serve the main web interface"""
    return FileResponse(static_dir / "index.html")


@app.get("/api/config")
async def get_config():
    """Get current configuration"""
    try:
        config_path = Path(__file__).parent / "config" / "config.toml"
        if config_path.exists():
            with open(config_path, "rb") as f:
                config_data = tomllib.load(f)
            return {"success": True, "config": config_data}
        else:
            # Return example config if no config exists
            example_path = Path(__file__).parent / "config" / "config.example.toml"
            with open(example_path, "rb") as f:
                config_data = tomllib.load(f)
            return {"success": True, "config": config_data, "is_example": True}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to load config: {str(e)}")


@app.post("/api/config")
async def update_config(request: ConfigUpdateRequest):
    """Update configuration file"""
    try:
        config_path = Path(__file__).parent / "config" / "config.toml"
        
        # Convert dict to TOML format
        toml_content = dict_to_toml(request.config_data)
        
        with open(config_path, "w", encoding="utf-8") as f:
            f.write(toml_content)
        
        return {"success": True, "message": "Configuration updated successfully"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to update config: {str(e)}")


@app.post("/api/sessions")
async def create_session(request: CreateSessionRequest):
    """Create a new agent session"""
    try:
        session_id = session_manager.create_session(request.agent_type)
        return {"success": True, "session_id": session_id, "agent_type": request.agent_type}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to create session: {str(e)}")


@app.get("/api/sessions/{session_id}")
async def get_session(session_id: str):
    """Get session information and chat history"""
    session = session_manager.get_session(session_id)
    if not session:
        raise HTTPException(status_code=404, detail="Session not found")
    
    return {
        "success": True,
        "session_id": session_id,
        "agent_type": session.agent_type,
        "messages": session.messages,
        "created_at": session.created_at.isoformat(),
        "last_activity": session.last_activity.isoformat()
    }


@app.delete("/api/sessions/{session_id}")
async def delete_session(session_id: str):
    """Delete a session"""
    try:
        await session_manager.cleanup_session(session_id)
        return {"success": True, "message": "Session deleted successfully"}
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Failed to delete session: {str(e)}")


@app.post("/api/chat")
async def chat(request: ChatRequest):
    """Send a message to the agent and get response"""
    try:
        # Create session if not provided
        if not request.session_id:
            request.session_id = session_manager.create_session(request.agent_type)
        
        session = session_manager.get_session(request.session_id)
        if not session:
            raise HTTPException(status_code=404, detail="Session not found")
        
        # Send message and get response
        response = await session.send_message(request.message)
        
        return {
            "success": True,
            "response": response,
            "session_id": request.session_id,
            "messages": session.messages
        }
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Chat failed: {str(e)}")


@app.get("/api/agent-types")
async def get_agent_types():
    """Get available agent types"""
    return {
        "success": True,
        "agent_types": [
            {
                "id": "manus",
                "name": "Manus Agent",
                "description": "General-purpose AI agent with comprehensive tool support"
            },
            {
                "id": "mcp",
                "name": "MCP Agent", 
                "description": "Model Context Protocol agent with remote tool access"
            },
            {
                "id": "flow",
                "name": "Flow Agent",
                "description": "Multi-agent workflow with planning and data analysis capabilities"
            }
        ]
    }


@app.get("/api/status")
async def get_status():
    """Get system status"""
    try:
        # Check if config file exists and is valid
        config_path = Path(__file__).parent / "config" / "config.toml"
        config_valid = config_path.exists()
        
        # Check if we can run a simple test
        test_cmd = ["python", "-c", "print('OpenManus is ready')"]
        process = await asyncio.create_subprocess_exec(
            *test_cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=Path(__file__).parent
        )
        stdout, stderr = await process.communicate()
        python_ready = process.returncode == 0
        
        return {
            "success": True,
            "status": {
                "config_valid": config_valid,
                "python_ready": python_ready,
                "active_sessions": len(session_manager.sessions)
            }
        }
    except Exception as e:
        return {"success": False, "error": str(e)}


def dict_to_toml(data: Dict[str, Any], indent: int = 0) -> str:
    """Convert dictionary to TOML format"""
    lines = []
    indent_str = "  " * indent
    
    # Handle top-level key-value pairs first
    for key, value in data.items():
        if isinstance(value, dict):
            continue  # Handle sections later
        elif isinstance(value, str):
            lines.append(f'{indent_str}{key} = "{value}"')
        elif isinstance(value, bool):
            lines.append(f'{indent_str}{key} = {str(value).lower()}')
        elif isinstance(value, (int, float)):
            lines.append(f'{indent_str}{key} = {value}')
        elif isinstance(value, list):
            if all(isinstance(item, str) for item in value):
                formatted_list = '[' + ', '.join(f'"{item}"' for item in value) + ']'
                lines.append(f'{indent_str}{key} = {formatted_list}')
    
    # Handle sections (nested dictionaries)
    for key, value in data.items():
        if isinstance(value, dict):
            if indent == 0:
                lines.append(f'\n[{key}]')
            else:
                lines.append(f'\n{indent_str}[{key}]')
            lines.append(dict_to_toml(value, indent + 1))
    
    return '\n'.join(lines)


# Mount static files
app.mount("/static", StaticFiles(directory=static_dir), name="static")


async def create_static_files():
    """Create static HTML, CSS, and JS files"""
    
    # Create index.html
    html_content = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
    <meta charset="UTF-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
    <title>OpenManus Web GUI</title>
    <link rel="stylesheet" href="/static/style.css">
    <link href="https://cdnjs.cloudflare.com/ajax/libs/font-awesome/6.0.0/css/all.min.css" rel="stylesheet">
</head>
<body>
    <div class="container">
        <!-- Header -->
        <header class="header">
            <div class="header-content">
                <h1><i class="fas fa-robot"></i> OpenManus Web GUI</h1>
                <div class="header-controls">
                    <select id="agentSelect" class="agent-select">
                        <option value="manus">Manus Agent</option>
                        <option value="mcp">MCP Agent</option>
                        <option value="flow">Flow Agent</option>
                    </select>
                    <button id="configBtn" class="btn btn-secondary">
                        <i class="fas fa-cog"></i> 配置
                    </button>
                    <button id="newSessionBtn" class="btn btn-primary">
                        <i class="fas fa-plus"></i> 新会话
                    </button>
                </div>
            </div>
        </header>

        <!-- Main Content -->
        <div class="main-content">
            <!-- Sidebar -->
            <aside class="sidebar">
                <div class="sidebar-header">
                    <h3><i class="fas fa-comments"></i> 会话历史</h3>
                </div>
                <div id="sessionList" class="session-list">
                    <!-- Sessions will be populated here -->
                </div>
                <div class="sidebar-footer">
                    <div class="status-info">
                        <div id="statusIndicator" class="status-indicator status-offline"></div>
                        <span id="statusText">检查状态中...</span>
                    </div>
                </div>
            </aside>

            <!-- Chat Area -->
            <main class="chat-area">
                <div id="chatContainer" class="chat-container">
                    <div class="welcome-message">
                        <div class="welcome-content">
                            <i class="fas fa-robot welcome-icon"></i>
                            <h2>欢迎使用 OpenManus</h2>
                            <p>选择一个Agent类型并开始对话</p>
                            <div class="agent-info">
                                <div class="agent-card">
                                    <h4>Manus Agent</h4>
                                    <p>通用AI助手，支持文件操作、代码执行、浏览器自动化等多种工具</p>
                                </div>
                                <div class="agent-card">
                                    <h4>MCP Agent</h4>
                                    <p>支持模型上下文协议的远程工具访问，可扩展更多功能</p>
                                </div>
                                <div class="agent-card">
                                    <h4>Flow Agent</h4>
                                    <p>多智能体工作流，支持复杂任务规划和数据分析</p>
                                </div>
                            </div>
                            <div class="setup-notice">
                                <h4><i class="fas fa-info-circle"></i> 使用前请配置</h4>
                                <p>点击右上角的"配置"按钮，设置您的API密钥和其他参数</p>
                            </div>
                        </div>
                    </div>
                </div>
                
                <!-- Chat Input -->
                <div class="chat-input-container">
                    <div class="chat-input-wrapper">
                        <textarea id="messageInput" placeholder="输入您的消息..." rows="1"></textarea>
                        <button id="sendBtn" class="send-btn">
                            <i class="fas fa-paper-plane"></i>
                        </button>
                    </div>
                </div>
            </main>
        </div>
    </div>

    <!-- Configuration Modal -->
    <div id="configModal" class="modal">
        <div class="modal-content">
            <div class="modal-header">
                <h2><i class="fas fa-cog"></i> 配置设置</h2>
                <button id="closeConfigBtn" class="close-btn">
                    <i class="fas fa-times"></i>
                </button>
            </div>
            <div class="modal-body">
                <div class="config-notice">
                    <div class="notice-box">
                        <i class="fas fa-exclamation-triangle"></i>
                        <div>
                            <h4>重要提示</h4>
                            <p>请在下方配置您的API密钥。支持OpenAI、Anthropic、Azure、Ollama等多种模型。</p>
                        </div>
                    </div>
                </div>
                
                <div class="config-content">
                    <div id="configEditor" class="config-editor">
                        <textarea id="configTextarea" placeholder="配置将在这里显示..."></textarea>
                    </div>
                </div>
                
                <div class="modal-footer">
                    <button id="saveConfigBtn" class="btn btn-primary">
                        <i class="fas fa-save"></i> 保存配置
                    </button>
                    <button id="resetConfigBtn" class="btn btn-secondary">
                        <i class="fas fa-undo"></i> 重置
                    </button>
                </div>
            </div>
        </div>
    </div>

    <!-- Loading Overlay -->
    <div id="loadingOverlay" class="loading-overlay">
        <div class="loading-spinner">
            <i class="fas fa-spinner fa-spin"></i>
            <p>AI正在思考中...</p>
        </div>
    </div>

    <script src="/static/script.js"></script>
</body>
</html>"""

    with open(static_dir / "index.html", "w", encoding="utf-8") as f:
        f.write(html_content)

    # Create enhanced CSS file
    css_content = """/* OpenManus Web GUI Styles */
* {
    margin: 0;
    padding: 0;
    box-sizing: border-box;
}

body {
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
    background: linear-gradient(135deg, #667eea 0%, #764ba2 100%);
    min-height: 100vh;
    color: #333;
}

.container {
    display: flex;
    flex-direction: column;
    height: 100vh;
}

/* Header */
.header {
    background: rgba(255, 255, 255, 0.95);
    backdrop-filter: blur(10px);
    border-bottom: 1px solid rgba(0, 0, 0, 0.1);
    padding: 1rem 2rem;
    box-shadow: 0 2px 10px rgba(0, 0, 0, 0.1);
}

.header-content {
    display: flex;
    justify-content: space-between;
    align-items: center;
    max-width: 1400px;
    margin: 0 auto;
}

.header h1 {
    color: #4a5568;
    font-size: 1.5rem;
    font-weight: 600;
}

.header h1 i {
    color: #667eea;
    margin-right: 0.5rem;
}

.header-controls {
    display: flex;
    gap: 1rem;
    align-items: center;
}

.agent-select {
    padding: 0.5rem 1rem;
    border: 1px solid #e2e8f0;
    border-radius: 8px;
    background: white;
    font-size: 0.9rem;
    cursor: pointer;
}

.btn {
    padding: 0.5rem 1rem;
    border: none;
    border-radius: 8px;
    cursor: pointer;
    font-size: 0.9rem;
    font-weight: 500;
    transition: all 0.2s;
    display: inline-flex;
    align-items: center;
    gap: 0.5rem;
}

.btn-primary {
    background: #667eea;
    color: white;
}

.btn-primary:hover {
    background: #5a67d8;
    transform: translateY(-1px);
}

.btn-secondary {
    background: #e2e8f0;
    color: #4a5568;
}

.btn-secondary:hover {
    background: #cbd5e0;
}

/* Main Content */
.main-content {
    display: flex;
    flex: 1;
    max-width: 1400px;
    margin: 0 auto;
    width: 100%;
    gap: 1rem;
    padding: 1rem 2rem;
}

/* Sidebar */
.sidebar {
    width: 300px;
    background: rgba(255, 255, 255, 0.95);
    backdrop-filter: blur(10px);
    border-radius: 12px;
    box-shadow: 0 4px 20px rgba(0, 0, 0, 0.1);
    overflow: hidden;
    display: flex;
    flex-direction: column;
}

.sidebar-header {
    padding: 1rem;
    background: #f7fafc;
    border-bottom: 1px solid #e2e8f0;
}

.sidebar-header h3 {
    color: #4a5568;
    font-size: 1rem;
    font-weight: 600;
}

.session-list {
    padding: 1rem;
    flex: 1;
    overflow-y: auto;
}

.sidebar-footer {
    padding: 1rem;
    border-top: 1px solid #e2e8f0;
    background: #f7fafc;
}

.status-info {
    display: flex;
    align-items: center;
    font-size: 0.8rem;
    color: #718096;
}

.session-item {
    padding: 0.75rem;
    margin-bottom: 0.5rem;
    background: #f7fafc;
    border-radius: 8px;
    cursor: pointer;
    transition: all 0.2s;
    border-left: 3px solid transparent;
}

.session-item:hover {
    background: #edf2f7;
    transform: translateX(2px);
}

.session-item.active {
    background: #e6fffa;
    border-left-color: #667eea;
}

.session-title {
    font-weight: 500;
    color: #2d3748;
    margin-bottom: 0.25rem;
}

.session-meta {
    font-size: 0.8rem;
    color: #718096;
}

/* Chat Area */
.chat-area {
    flex: 1;
    display: flex;
    flex-direction: column;
    background: rgba(255, 255, 255, 0.95);
    backdrop-filter: blur(10px);
    border-radius: 12px;
    box-shadow: 0 4px 20px rgba(0, 0, 0, 0.1);
    overflow: hidden;
}

.chat-container {
    flex: 1;
    padding: 1rem;
    overflow-y: auto;
    display: flex;
    flex-direction: column;
    gap: 1rem;
}

/* Welcome Message */
.welcome-message {
    display: flex;
    align-items: center;
    justify-content: center;
    height: 100%;
    text-align: center;
}

.welcome-content {
    max-width: 600px;
}

.welcome-icon {
    font-size: 4rem;
    color: #667eea;
    margin-bottom: 1rem;
}

.welcome-content h2 {
    color: #2d3748;
    margin-bottom: 0.5rem;
}

.welcome-content p {
    color: #718096;
    margin-bottom: 2rem;
}

.agent-info {
    display: grid;
    grid-template-columns: repeat(auto-fit, minmax(200px, 1fr));
    gap: 1rem;
    margin-top: 2rem;
}

.agent-card {
    background: #f7fafc;
    padding: 1rem;
    border-radius: 8px;
    border-left: 3px solid #667eea;
}

.agent-card h4 {
    color: #2d3748;
    margin-bottom: 0.5rem;
}

.agent-card p {
    color: #718096;
    font-size: 0.9rem;
}

.setup-notice {
    margin-top: 2rem;
    padding: 1rem;
    background: #fff5f5;
    border-radius: 8px;
    border-left: 3px solid #f56565;
}

.setup-notice h4 {
    color: #c53030;
    margin-bottom: 0.5rem;
}

.setup-notice p {
    color: #742a2a;
    font-size: 0.9rem;
}

/* Chat Messages */
.message {
    display: flex;
    margin-bottom: 1rem;
    animation: fadeIn 0.3s ease-in;
}

.message.user {
    justify-content: flex-end;
}

.message.assistant {
    justify-content: flex-start;
}

.message-content {
    max-width: 70%;
    padding: 1rem;
    border-radius: 12px;
    position: relative;
}

.message.user .message-content {
    background: #667eea;
    color: white;
    border-bottom-right-radius: 4px;
}

.message.assistant .message-content {
    background: #f7fafc;
    color: #2d3748;
    border-bottom-left-radius: 4px;
    border: 1px solid #e2e8f0;
}

.message-text {
    white-space: pre-wrap;
    word-wrap: break-word;
    line-height: 1.5;
}

.message-time {
    font-size: 0.7rem;
    opacity: 0.7;
    margin-top: 0.5rem;
}

/* Chat Input */
.chat-input-container {
    padding: 1rem;
    border-top: 1px solid #e2e8f0;
    background: #f7fafc;
}

.chat-input-wrapper {
    display: flex;
    gap: 0.5rem;
    align-items: flex-end;
}

#messageInput {
    flex: 1;
    padding: 0.75rem;
    border: 1px solid #e2e8f0;
    border-radius: 8px;
    resize: none;
    font-family: inherit;
    font-size: 0.9rem;
    max-height: 120px;
    min-height: 40px;
}

#messageInput:focus {
    outline: none;
    border-color: #667eea;
    box-shadow: 0 0 0 3px rgba(102, 126, 234, 0.1);
}

.send-btn {
    padding: 0.75rem;
    background: #667eea;
    color: white;
    border: none;
    border-radius: 8px;
    cursor: pointer;
    transition: all 0.2s;
    min-width: 50px;
}

.send-btn:hover {
    background: #5a67d8;
    transform: translateY(-1px);
}

.send-btn:disabled {
    background: #cbd5e0;
    cursor: not-allowed;
    transform: none;
}

/* Modal */
.modal {
    display: none;
    position: fixed;
    top: 0;
    left: 0;
    width: 100%;
    height: 100%;
    background: rgba(0, 0, 0, 0.5);
    z-index: 1000;
}

.modal.show {
    display: flex;
    align-items: center;
    justify-content: center;
}

.modal-content {
    background: white;
    border-radius: 12px;
    width: 90%;
    max-width: 800px;
    max-height: 90vh;
    overflow: hidden;
    box-shadow: 0 10px 40px rgba(0, 0, 0, 0.2);
}

.modal-header {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 1rem 1.5rem;
    border-bottom: 1px solid #e2e8f0;
    background: #f7fafc;
}

.modal-header h2 {
    color: #2d3748;
    font-size: 1.25rem;
}

.close-btn {
    background: none;
    border: none;
    font-size: 1.2rem;
    cursor: pointer;
    color: #718096;
    padding: 0.25rem;
}

.close-btn:hover {
    color: #2d3748;
}

.modal-body {
    padding: 1.5rem;
    max-height: calc(90vh - 120px);
    overflow-y: auto;
}

.config-notice {
    margin-bottom: 1rem;
}

.notice-box {
    display: flex;
    align-items: flex-start;
    gap: 1rem;
    padding: 1rem;
    background: #fffaf0;
    border-radius: 8px;
    border-left: 4px solid #ed8936;
}

.notice-box i {
    color: #ed8936;
    font-size: 1.2rem;
    margin-top: 0.2rem;
}

.notice-box h4 {
    color: #c05621;
    margin-bottom: 0.5rem;
}

.notice-box p {
    color: #9c4221;
    font-size: 0.9rem;
}

.config-editor {
    margin-top: 1rem;
}

#configTextarea {
    width: 100%;
    height: 400px;
    padding: 1rem;
    border: 1px solid #e2e8f0;
    border-radius: 8px;
    font-family: 'Monaco', 'Menlo', 'Ubuntu Mono', monospace;
    font-size: 0.9rem;
    resize: vertical;
    line-height: 1.4;
}

.modal-footer {
    display: flex;
    gap: 1rem;
    justify-content: flex-end;
    padding: 1rem 1.5rem;
    border-top: 1px solid #e2e8f0;
    background: #f7fafc;
}

/* Loading Overlay */
.loading-overlay {
    display: none;
    position: fixed;
    top: 0;
    left: 0;
    width: 100%;
    height: 100%;
    background: rgba(0, 0, 0, 0.5);
    z-index: 2000;
    align-items: center;
    justify-content: center;
}

.loading-overlay.show {
    display: flex;
}

.loading-spinner {
    background: white;
    padding: 2rem;
    border-radius: 12px;
    text-align: center;
    box-shadow: 0 10px 40px rgba(0, 0, 0, 0.2);
}

.loading-spinner i {
    font-size: 2rem;
    color: #667eea;
    margin-bottom: 1rem;
}

.loading-spinner p {
    color: #4a5568;
    font-weight: 500;
}

/* Animations */
@keyframes fadeIn {
    from {
        opacity: 0;
        transform: translateY(10px);
    }
    to {
        opacity: 1;
        transform: translateY(0);
    }
}

/* Status Indicators */
.status-indicator {
    display: inline-block;
    width: 8px;
    height: 8px;
    border-radius: 50%;
    margin-right: 0.5rem;
}

.status-online {
    background: #48bb78;
}

.status-offline {
    background: #f56565;
}

.status-processing {
    background: #ed8936;
    animation: pulse 1.5s infinite;
}

@keyframes pulse {
    0%, 100% {
        opacity: 1;
    }
    50% {
        opacity: 0.5;
    }
}

/* Error Messages */
.error-message {
    background: #fed7d7;
    color: #c53030;
    padding: 1rem;
    border-radius: 8px;
    border-left: 4px solid #f56565;
    margin: 1rem 0;
}

.success-message {
    background: #c6f6d5;
    color: #2f855a;
    padding: 1rem;
    border-radius: 8px;
    border-left: 4px solid #48bb78;
    margin: 1rem 0;
}

.warning-message {
    background: #fefcbf;
    color: #975a16;
    padding: 1rem;
    border-radius: 8px;
    border-left: 4px solid #ed8936;
    margin: 1rem 0;
}

/* Code Blocks */
.message-content pre {
    background: #2d3748;
    color: #e2e8f0;
    padding: 1rem;
    border-radius: 8px;
    overflow-x: auto;
    margin: 0.5rem 0;
    font-family: 'Monaco', 'Menlo', 'Ubuntu Mono', monospace;
    font-size: 0.85rem;
}

.message-content code {
    background: #edf2f7;
    color: #2d3748;
    padding: 0.2rem 0.4rem;
    border-radius: 4px;
    font-family: 'Monaco', 'Menlo', 'Ubuntu Mono', monospace;
    font-size: 0.85rem;
}

/* Responsive Design */
@media (max-width: 768px) {
    .main-content {
        flex-direction: column;
        padding: 0.5rem;
    }
    
    .sidebar {
        width: 100%;
        height: 200px;
    }
    
    .header-content {
        flex-direction: column;
        gap: 1rem;
    }
    
    .header-controls {
        width: 100%;
        justify-content: space-between;
    }
    
    .agent-info {
        grid-template-columns: 1fr;
    }
}

/* Scrollbar Styling */
::-webkit-scrollbar {
    width: 6px;
}

::-webkit-scrollbar-track {
    background: #f1f1f1;
    border-radius: 3px;
}

::-webkit-scrollbar-thumb {
    background: #cbd5e0;
    border-radius: 3px;
}

::-webkit-scrollbar-thumb:hover {
    background: #a0aec0;
}
"""

    with open(static_dir / "style.css", "w", encoding="utf-8") as f:
        f.write(css_content)

    # Create enhanced JavaScript file
    js_content = """// OpenManus Web GUI JavaScript

class OpenManusGUI {
    constructor() {
        this.currentSessionId = null;
        this.currentAgentType = 'manus';
        this.websocket = null;
        this.sessions = new Map();
        
        this.initializeElements();
        this.bindEvents();
        this.loadConfig();
        this.checkStatus();
    }

    initializeElements() {
        this.elements = {
            agentSelect: document.getElementById('agentSelect'),
            configBtn: document.getElementById('configBtn'),
            newSessionBtn: document.getElementById('newSessionBtn'),
            sessionList: document.getElementById('sessionList'),
            chatContainer: document.getElementById('chatContainer'),
            messageInput: document.getElementById('messageInput'),
            sendBtn: document.getElementById('sendBtn'),
            configModal: document.getElementById('configModal'),
            closeConfigBtn: document.getElementById('closeConfigBtn'),
            configTextarea: document.getElementById('configTextarea'),
            saveConfigBtn: document.getElementById('saveConfigBtn'),
            resetConfigBtn: document.getElementById('resetConfigBtn'),
            loadingOverlay: document.getElementById('loadingOverlay'),
            statusIndicator: document.getElementById('statusIndicator'),
            statusText: document.getElementById('statusText')
        };
    }

    bindEvents() {
        // Header controls
        this.elements.agentSelect.addEventListener('change', (e) => {
            this.currentAgentType = e.target.value;
        });

        this.elements.configBtn.addEventListener('click', () => {
            this.showConfigModal();
        });

        this.elements.newSessionBtn.addEventListener('click', () => {
            this.createNewSession();
        });

        // Chat input
        this.elements.messageInput.addEventListener('keydown', (e) => {
            if (e.key === 'Enter' && !e.shiftKey) {
                e.preventDefault();
                this.sendMessage();
            }
        });

        this.elements.sendBtn.addEventListener('click', () => {
            this.sendMessage();
        });

        // Config modal
        this.elements.closeConfigBtn.addEventListener('click', () => {
            this.hideConfigModal();
        });

        this.elements.saveConfigBtn.addEventListener('click', () => {
            this.saveConfig();
        });

        this.elements.resetConfigBtn.addEventListener('click', () => {
            this.loadConfig();
        });

        // Modal backdrop click
        this.elements.configModal.addEventListener('click', (e) => {
            if (e.target === this.elements.configModal) {
                this.hideConfigModal();
            }
        });
    }

    async checkStatus() {
        try {
            const response = await fetch('/api/status');
            const data = await response.json();
            
            if (data.success) {
                const status = data.status;
                if (status.config_valid && status.python_ready) {
                    this.updateStatus('online', '系统就绪');
                } else {
                    this.updateStatus('offline', '需要配置');
                }
            } else {
                this.updateStatus('offline', '系统错误');
            }
        } catch (error) {
            this.updateStatus('offline', '连接失败');
        }
        
        // Check status every 30 seconds
        setTimeout(() => this.checkStatus(), 30000);
    }

    updateStatus(status, text) {
        this.elements.statusIndicator.className = `status-indicator status-${status}`;
        this.elements.statusText.textContent = text;
    }

    async createNewSession() {
        try {
            this.showLoading();
            
            const response = await fetch('/api/sessions', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify({
                    agent_type: this.currentAgentType
                })
            });

            const data = await response.json();
            
            if (data.success) {
                this.currentSessionId = data.session_id;
                this.addSessionToList(data.session_id, this.currentAgentType);
                this.clearChat();
                this.showWelcomeMessage();
            } else {
                this.showError('Failed to create session');
            }
        } catch (error) {
            this.showError('Network error: ' + error.message);
        } finally {
            this.hideLoading();
        }
    }

    addSessionToList(sessionId, agentType) {
        const sessionItem = document.createElement('div');
        sessionItem.className = 'session-item';
        sessionItem.dataset.sessionId = sessionId;
        
        const now = new Date();
        sessionItem.innerHTML = `
            <div class="session-title">${agentType.toUpperCase()} Session</div>
            <div class="session-meta">${now.toLocaleTimeString()}</div>
        `;
        
        sessionItem.addEventListener('click', () => {
            this.switchSession(sessionId);
        });
        
        this.elements.sessionList.appendChild(sessionItem);
        this.switchSession(sessionId);
    }

    async switchSession(sessionId) {
        try {
            // Update UI
            document.querySelectorAll('.session-item').forEach(item => {
                item.classList.remove('active');
            });
            const sessionElement = document.querySelector(`[data-session-id="${sessionId}"]`);
            if (sessionElement) {
                sessionElement.classList.add('active');
            }
            
            this.currentSessionId = sessionId;
            
            // Load session data
            const response = await fetch(`/api/sessions/${sessionId}`);
            const data = await response.json();
            
            if (data.success) {
                this.loadChatHistory(data.messages);
                this.currentAgentType = data.agent_type;
                this.elements.agentSelect.value = data.agent_type;
            }
        } catch (error) {
            this.showError('Failed to switch session: ' + error.message);
        }
    }

    loadChatHistory(messages) {
        this.clearChat();
        
        if (messages.length === 0) {
            this.showWelcomeMessage();
            return;
        }
        
        messages.forEach(msg => {
            this.addMessageToChat(msg.role, msg.content, msg.timestamp);
        });
        
        this.scrollToBottom();
    }

    async sendMessage() {
        const message = this.elements.messageInput.value.trim();
        if (!message) return;

        // Clear input
        this.elements.messageInput.value = '';
        
        // Create session if needed
        if (!this.currentSessionId) {
            await this.createNewSession();
        }

        // Add user message to chat
        this.addMessageToChat('user', message);
        this.scrollToBottom();

        // Disable send button and show processing
        this.elements.sendBtn.disabled = true;
        this.elements.sendBtn.innerHTML = '<i class="fas fa-spinner fa-spin"></i>';
        this.updateStatus('processing', '处理中...');

        try {
            const response = await fetch('/api/chat', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify({
                    message: message,
                    agent_type: this.currentAgentType,
                    session_id: this.currentSessionId
                })
            });

            const data = await response.json();
            
            if (data.success) {
                this.addMessageToChat('assistant', data.response);
                this.currentSessionId = data.session_id;
                this.updateStatus('online', '系统就绪');
            } else {
                this.addMessageToChat('assistant', 'Error: Failed to get response');
                this.updateStatus('offline', '处理失败');
            }
        } catch (error) {
            this.addMessageToChat('assistant', 'Network error: ' + error.message);
            this.updateStatus('offline', '网络错误');
        } finally {
            // Re-enable send button
            this.elements.sendBtn.disabled = false;
            this.elements.sendBtn.innerHTML = '<i class="fas fa-paper-plane"></i>';
            this.scrollToBottom();
        }
    }

    addMessageToChat(role, content, timestamp = null) {
        const messageDiv = document.createElement('div');
        messageDiv.className = `message ${role}`;
        
        const time = timestamp ? new Date(timestamp).toLocaleTimeString() : new Date().toLocaleTimeString();
        
        messageDiv.innerHTML = `
            <div class="message-content">
                <div class="message-text">${this.formatMessage(content)}</div>
                <div class="message-time">${time}</div>
            </div>
        `;
        
        this.elements.chatContainer.appendChild(messageDiv);
        
        // Hide welcome message if it exists
        const welcomeMsg = this.elements.chatContainer.querySelector('.welcome-message');
        if (welcomeMsg) {
            welcomeMsg.style.display = 'none';
        }
    }

    formatMessage(content) {
        // Basic formatting for code blocks and line breaks
        return content
            .replace(/```([\\s\\S]*?)```/g, '<pre><code>$1</code></pre>')
            .replace(/`([^`]+)`/g, '<code>$1</code>')
            .replace(/\\n/g, '<br>')
            .replace(/\\t/g, '&nbsp;&nbsp;&nbsp;&nbsp;');
    }

    clearChat() {
        this.elements.chatContainer.innerHTML = '';
    }

    showWelcomeMessage() {
        this.elements.chatContainer.innerHTML = `
            <div class="welcome-message">
                <div class="welcome-content">
                    <i class="fas fa-robot welcome-icon"></i>
                    <h2>欢迎使用 OpenManus</h2>
                    <p>选择一个Agent类型并开始对话</p>
                    <div class="agent-info">
                        <div class="agent-card">
                            <h4>Manus Agent</h4>
                            <p>通用AI助手，支持文件操作、代码执行、浏览器自动化等多种工具</p>
                        </div>
                        <div class="agent-card">
                            <h4>MCP Agent</h4>
                            <p>支持模型上下文协议的远程工具访问，可扩展更多功能</p>
                        </div>
                        <div class="agent-card">
                            <h4>Flow Agent</h4>
                            <p>多智能体工作流，支持复杂任务规划和数据分析</p>
                        </div>
                    </div>
                    <div class="setup-notice">
                        <h4><i class="fas fa-info-circle"></i> 使用前请配置</h4>
                        <p>点击右上角的"配置"按钮，设置您的API密钥和其他参数</p>
                    </div>
                </div>
            </div>
        `;
    }

    scrollToBottom() {
        this.elements.chatContainer.scrollTop = this.elements.chatContainer.scrollHeight;
    }

    async showConfigModal() {
        this.elements.configModal.classList.add('show');
        await this.loadConfig();
    }

    hideConfigModal() {
        this.elements.configModal.classList.remove('show');
    }

    async loadConfig() {
        try {
            const response = await fetch('/api/config');
            const data = await response.json();
            
            if (data.success) {
                this.elements.configTextarea.value = this.objectToToml(data.config);
                if (data.is_example) {
                    this.showMessage('当前显示的是示例配置，请根据需要修改API密钥', 'warning');
                }
            }
        } catch (error) {
            this.showError('Failed to load config: ' + error.message);
        }
    }

    async saveConfig() {
        try {
            this.showLoading();
            
            const configText = this.elements.configTextarea.value;
            const configData = this.tomlToObject(configText);
            
            const response = await fetch('/api/config', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                },
                body: JSON.stringify({
                    config_data: configData
                })
            });

            const data = await response.json();
            
            if (data.success) {
                this.showMessage('配置保存成功！重启应用后生效', 'success');
                this.hideConfigModal();
                this.checkStatus(); // Recheck status after config update
            } else {
                this.showError('Failed to save config');
            }
        } catch (error) {
            this.showError('Failed to save config: ' + error.message);
        } finally {
            this.hideLoading();
        }
    }

    objectToToml(obj, indent = 0) {
        let result = '';
        const indentStr = '  '.repeat(indent);
        
        // Handle top-level key-value pairs first
        for (const [key, value] of Object.entries(obj)) {
            if (typeof value === 'object' && value !== null && !Array.isArray(value)) {
                continue; // Handle sections later
            }
            
            if (typeof value === 'string') {
                result += `${indentStr}${key} = "${value}"\\n`;
            } else if (typeof value === 'boolean') {
                result += `${indentStr}${key} = ${value}\\n`;
            } else if (typeof value === 'number') {
                result += `${indentStr}${key} = ${value}\\n`;
            } else if (Array.isArray(value)) {
                const arrayStr = '[' + value.map(item => `"${item}"`).join(', ') + ']';
                result += `${indentStr}${key} = ${arrayStr}\\n`;
            }
        }
        
        // Handle sections (nested objects)
        for (const [key, value] of Object.entries(obj)) {
            if (typeof value === 'object' && value !== null && !Array.isArray(value)) {
                if (indent === 0) {
                    result += `\\n[${key}]\\n`;
                } else {
                    result += `\\n${indentStr}[${key}]\\n`;
                }
                result += this.objectToToml(value, indent + 1);
            }
        }
        
        return result;
    }

    tomlToObject(tomlText) {
        // Simple TOML parser
        const lines = tomlText.split('\\n');
        const result = {};
        let currentSection = result;
        
        for (const line of lines) {
            const trimmed = line.trim();
            if (!trimmed || trimmed.startsWith('#')) continue;
            
            // Section headers
            if (trimmed.startsWith('[') && trimmed.endsWith(']')) {
                const sectionName = trimmed.slice(1, -1);
                const parts = sectionName.split('.');
                
                currentSection = result;
                
                for (const part of parts) {
                    if (!currentSection[part]) {
                        currentSection[part] = {};
                    }
                    currentSection = currentSection[part];
                }
                continue;
            }
            
            // Key-value pairs
            const equalIndex = trimmed.indexOf('=');
            if (equalIndex > 0) {
                const key = trimmed.substring(0, equalIndex).trim();
                let value = trimmed.substring(equalIndex + 1).trim();
                
                // Parse value
                if (value.startsWith('"') && value.endsWith('"')) {
                    value = value.slice(1, -1);
                } else if (value === 'true') {
                    value = true;
                } else if (value === 'false') {
                    value = false;
                } else if (!isNaN(value) && value !== '') {
                    value = parseFloat(value);
                } else if (value.startsWith('[') && value.endsWith(']')) {
                    // Simple array parsing
                    const arrayContent = value.slice(1, -1);
                    if (arrayContent.trim()) {
                        value = arrayContent.split(',').map(item => item.trim().replace(/"/g, ''));
                    } else {
                        value = [];
                    }
                }
                
                currentSection[key] = value;
            }
        }
        
        return result;
    }

    showLoading() {
        this.elements.loadingOverlay.classList.add('show');
    }

    hideLoading() {
        this.elements.loadingOverlay.classList.remove('show');
    }

    showMessage(message, type = 'info') {
        // Create a temporary message element
        const messageDiv = document.createElement('div');
        messageDiv.className = `${type}-message`;
        messageDiv.textContent = message;
        
        // Add to top of chat container
        this.elements.chatContainer.insertBefore(messageDiv, this.elements.chatContainer.firstChild);
        
        // Remove after 5 seconds
        setTimeout(() => {
            if (messageDiv.parentNode) {
                messageDiv.remove();
            }
        }, 5000);
    }

    showError(message) {
        this.showMessage(message, 'error');
    }

    // Auto-resize textarea
    autoResizeTextarea() {
        const textarea = this.elements.messageInput;
        textarea.style.height = 'auto';
        textarea.style.height = Math.min(textarea.scrollHeight, 120) + 'px';
    }
}

// Initialize the GUI when DOM is loaded
document.addEventListener('DOMContentLoaded', () => {
    window.openManusGUI = new OpenManusGUI();
    
    // Auto-resize message input
    const messageInput = document.getElementById('messageInput');
    messageInput.addEventListener('input', () => {
        window.openManusGUI.autoResizeTextarea();
    });
});

// Handle page unload
window.addEventListener('beforeunload', () => {
    if (window.openManusGUI && window.openManusGUI.websocket) {
        window.openManusGUI.websocket.close();
    }
});
"""

    with open(static_dir / "script.js", "w", encoding="utf-8") as f:
        f.write(js_content)


async def main():
    """Main function to run the web server"""
    # Create static directory and files if they don't exist
    await create_static_files()
    
    print("🚀 Starting OpenManus Web GUI...")
    print("📱 Access the web interface at: http://localhost:12000")
    print("🔧 Configure your API keys in the configuration panel")
    print("💡 Note: This GUI runs OpenManus scripts as subprocesses")
    
    # Run the server
    config_server = uvicorn.Config(
        app,
        host="0.0.0.0",
        port=12000,
        log_level="info",
        reload=False
    )
    server = uvicorn.Server(config_server)
    await server.serve()


if __name__ == "__main__":
    asyncio.run(main())