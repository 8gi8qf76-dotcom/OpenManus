// OpenManus Web GUI JavaScript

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
            .replace(/```([\s\S]*?)```/g, '<pre><code>$1</code></pre>')
            .replace(/`([^`]+)`/g, '<code>$1</code>')
            .replace(/\n/g, '<br>')
            .replace(/\t/g, '&nbsp;&nbsp;&nbsp;&nbsp;');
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
                result += `${indentStr}${key} = "${value}"\n`;
            } else if (typeof value === 'boolean') {
                result += `${indentStr}${key} = ${value}\n`;
            } else if (typeof value === 'number') {
                result += `${indentStr}${key} = ${value}\n`;
            } else if (Array.isArray(value)) {
                const arrayStr = '[' + value.map(item => `"${item}"`).join(', ') + ']';
                result += `${indentStr}${key} = ${arrayStr}\n`;
            }
        }
        
        // Handle sections (nested objects)
        for (const [key, value] of Object.entries(obj)) {
            if (typeof value === 'object' && value !== null && !Array.isArray(value)) {
                if (indent === 0) {
                    result += `\n[${key}]\n`;
                } else {
                    result += `\n${indentStr}[${key}]\n`;
                }
                result += this.objectToToml(value, indent + 1);
            }
        }
        
        return result;
    }

    tomlToObject(tomlText) {
        // Simple TOML parser
        const lines = tomlText.split('\n');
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
