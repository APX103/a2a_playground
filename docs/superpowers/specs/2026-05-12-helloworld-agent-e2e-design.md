# Helloworld Agent E2E 测试设计

**日期**: 2026-05-12
**状态**: Approved
**范围**: `agents/helloworld` 真实 agent 的端到端测试

## 概述

Host 组件已有完整的 e2e 测试覆盖（53 个测试用例，使用 FakeAgent）。本设计为 `agents/helloworld` agent 添加 e2e 测试，重点验证 **真实 LLM 调用** 和 **多 agent 协作** 场景——这些是 FakeAgent 无法覆盖的。

## 方案：In-Process + Real LLM（门控）

Host 和 helloworld agent 都在进程内启动（复用现有 e2e 模式），通过真实 LLM API 进行工具调用和多轮对话。所有测试通过 `@pytest.mark.real_llm` 标记门控，需要显式运行。

## 目录结构

```
e2e/
├── conftest.py          # 现有 Host e2e fixture
├── fake_agent.py        # 现有 FakeAgent
├── test_*.py            # 现有 Host e2e 测试
└── agents/              # 新增：agent e2e 测试
    ├── conftest.py      # agent e2e 专用 fixture
    ├── test_chat.py     # 单 agent 聊天 + 上下文连续性
    ├── test_multi_agent.py  # 多 agent 中继 / 链式调用
    ├── test_discovery.py    # Agent Card / 技能发现
    ├── test_a2a_protocol.py # A2A JSON-RPC 协议（非流式/任务生命周期/直连）
    └── test_errors.py       # 错误处理
```

## 基础设施

### conftest.py (`e2e/agents/conftest.py`)

**`real_host` fixture**:
- 创建完整 Host 实例（内存 SQLite DB + Registry + MessageBus + Tracer）
- 在随机端口上启动 HTTP 服务
- 返回 `E2EHostInfo`（复用 `e2e.conftest.E2EHostInfo`）
- 测试结束后关闭

**`helloworld_agents` fixture**:
- 读取项目根目录 `config.yaml`，提取 helloworld 类型的实例配置（agent-a、agent-b）
- 使用 `create_app(instance_name, host_url)` 创建真实 agent 的 Starlette app
- 为每个 agent 分配随机端口（不使用 config.yaml 中的端口，避免冲突）
- 在随机端口上启动 2 个 agent HTTP 服务
- 通过 Host Registry 注册这两个 agent
- 返回 `(host_info, agent_a_url, agent_b_url)`
- 测试结束后关闭所有 agent 服务

**LLM 可用性门控**:
- Session-scoped fixture `llm_available`
- 首次运行时发送最小化 `chat.completions.create`（model=config model, max_tokens=1）验证 API key
- 如果失败（key 缺失、网络不通、余额不足），所有 agent e2e 测试 `pytest.skip("LLM API not available")`
- `pytest_configure` 注册 `real_llm` marker
- 默认 `pytest` 不运行这些测试；需 `pytest e2e/agents/` 或 `pytest -m real_llm`

**SSE 辅助函数**:
- `async def send_sse_message(host_url, agent_name, message, context_id=None) -> list[dict]`
- 发送 A2A JSON-RPC `sendStreamingMessage` 请求
- 收集所有 SSE 事件并解析为 dict 列表
- 处理 JSON-RPC envelope 剥离

### 配置读取

- 从 `Path(__file__).resolve().parent.parent.parent / "config.yaml"` 读取
- 提取 `instances` 中 `type == "helloworld"` 的实例
- 提取全局 `llm` 配置（model, api_base, api_key）
- Agent 端口从 config 中读取但映射到随机端口，agent 名称保持不变

## 测试用例

### 模块：test_chat.py（单 agent 聊天）

#### TC-01: 单 agent 基本聊天
- **操作**: 通过 Host 向 agent-a 发送 "Hello, how are you?"
- **验证**:
  - SSE 流包含 `task` 事件（有 task_id）
  - 至少一个 `statusUpdate` 事件（state 为 WORKING）
  - 至少一个 `artifactUpdate` 事件（artifact 的 text 非空）
  - Host task repo 中有对应的 task 记录

#### TC-02: 上下文连续性
- **操作**: 同一 context_id 下，先发 "我叫 Alice"，等待响应后发 "我叫什么名字？"
- **验证**: 第二条回复中包含 "Alice"（不区分大小写）

#### TC-03: 空消息处理
- **操作**: 发送空字符串 ""
- **验证**: 仍然返回响应（非崩溃），SSE 流结构完整

#### TC-04: 并发请求
- **操作**: 用不同 context_id 同时向 agent-a 发 2 条消息
- **验证**: 两条消息都收到完整响应，响应内容不同或各自独立

### 模块：test_multi_agent.py（多 agent 协作）

#### TC-05: agent-a 中继消息给 agent-b
- **操作**: 向 agent-a 发送 "问 agent-b：2+2 等于几？"
- **验证**:
  - SSE 流中出现 tool_call 相关的 statusUpdate 事件（提到 send_to_agent 和 agent-b）
  - SSE 流中出现 tool_result 相关的 statusUpdate 事件
  - 最终 artifactUpdate 中包含结果（提到 4 或 四）
  - Host task trace 中有 TOOL_CALL 和 TOOL_RESULT 事件

#### TC-06: 链式调用验证
- **操作**: 向 agent-a 发送 "联系 agent-b 让它说个笑话"
- **验证**:
  - tool_call 事件提到 agent-b
  - 最终回复非空（agent-b 确实被调用并返回了内容）

#### TC-07: 工具调用追踪
- **操作**: 发送多 agent 消息后，通过 `GET /api/tasks/{task_id}/trace` 查询
- **验证**:
  - trace 列表非空
  - 包含 `event_type` 为 `TOOL_CALL` 的事件
  - 包含 `event_type` 为 `TOOL_RESULT` 的事件
  - `target_agent` 字段正确（指向 agent-b）

### 模块：test_discovery.py（Agent Card / 技能发现）

#### TC-08: 直接访问 Agent Card
- **操作**: GET `agent-a_url/.well-known/agent.json`
- **验证**:
  - `name` 为 "agent-a"
  - `version` 为 "0.1.0"
  - `capabilities.streaming` 为 true
  - `skills` 包含 chat 和 relay_to_agent

#### TC-09: agent-b 的 Agent Card 技能
- **操作**: GET `agent-b_url/.well-known/agent.json`
- **验证**: `skills` 只包含 chat，不包含 relay_to_agent

#### TC-10: Host 发现 API 返回真实 agent
- **操作**: GET `host_url/api/agents`
- **验证**:
  - 返回列表包含 agent-a 和 agent-b
  - agent-a 的 skills 包含 chat 和 relay_to_agent
  - agent-b 的 skills 只包含 chat
  - 两个 agent 的 status 都为 "connected"

#### TC-11: 单个 agent 详情
- **操作**: GET `host_url/api/agents/agent-a`
- **验证**:
  - description 非空
  - version 为 "0.1.0"
  - skills 正确

### 模块：test_errors.py（错误处理）

#### TC-12: 目标 agent 不存在
- **操作**: 向 agent-a 发送 "联系 agent-nonexistent 问好"
- **验证**:
  - tool_call 事件提到 send_to_agent 和 agent-nonexistent
  - 最终回复中包含错误信息（提到 "not found" 或 "不存在"）

#### TC-13: Host 无可用 agent 时直接发消息
- **操作**: 只启动 Host，不注册任何 agent，直接向 Host POST `/agent/agent-a`
- **验证**: 返回错误响应（非 200）

### 模块：test_a2a_protocol.py（A2A JSON-RPC 协议）

#### TC-14: 非流式 sendMessage
- **操作**: 直接向 agent-a 发送 JSON-RPC `SendMessage`（非 `SendStreamingMessage`），content="你好"
- **验证**:
  - 响应为普通 JSON（非 SSE 流），HTTP 200
  - 响应 JSON-RPC envelope 中 `result` 包含 `task` 或 `message` 字段
  - task 或 message 中有有效的文本内容

#### TC-15: 任务状态查询 GetTask
- **操作**: 先通过 `SendStreamingMessage` 发一条消息给 agent-a，从 SSE 流的 task 事件中获取 task_id。然后向 agent-a 发送 JSON-RPC `GetTask` 请求
- **验证**:
  - 响应包含 task 对象，`id` 与之前获取的 task_id 匹配
  - task 的 `status.state` 已完成（非 SUBMITTED/WORKING）

#### TC-16: 任务取消 CancelTask
- **操作**: 向 agent-a 发送 `CancelTask` 请求，task_id 为任意值（或已知的 task_id）
- **验证**:
  - agent 的 cancel 方法抛 NotImplementedError
  - JSON-RPC 响应中包含 error 信息（提到 "not supported" 或 "NotImplementedError"）

#### TC-17: 直接调 agent（绕过 Host proxy）
- **操作**: 直接 POST 到 agent-a 的 HTTP 端点（不经过 Host），发送 `SendStreamingMessage`，content="hello"
- **验证**:
  - SSE 流结构完整（task + statusUpdate + artifactUpdate）
  - artifactUpdate text 非空
  - Host task repo 中无记录（请求未经过 Host）

## 断言策略

LLM 返回不确定，所有断言采用结构化 + 宽松匹配：

| 场景 | 断言类型 | 示例 |
|------|----------|------|
| SSE 流结构 | 事件类型存在性 | `any(e.get("task") for e in events)` |
| 文本内容 | 子串匹配（in） | `"Alice" in response_text.lower()` |
| 工具调用 | 关键词出现 | `"send_to_agent" in status_text` |
| 错误信息 | 关键词出现 | `"not found" in response_text.lower()` |
| Agent Card | 字段精确匹配 | `card["name"] == "agent-a"` |
| 追踪事件 | 事件类型枚举 | `e["event_type"] in ("TOOL_CALL", "TOOL_RESULT")` |

## 与现有 e2e 测试的关系

- **完全独立**：`e2e/agents/` 有自己的 conftest.py，不依赖 FakeAgent
- **共享基础设施**：复用 `e2e.conftest` 中的 `_start_server`、`_get_random_port`、`E2EHostInfo`
- **不重复覆盖**：Host e2e 测试已覆盖代理/发现/注册/错误等 Host 层逻辑。agent e2e 专注于 agent 自身行为（LLM 调用、工具循环、上下文管理、多 agent 协作）
- **默认不运行**：`pytest` 不会自动执行 agent e2e 测试，需要显式指定

## 运行方式

```bash
# 运行所有 agent e2e 测试
pytest e2e/agents/ -v

# 只运行多 agent 测试
pytest e2e/agents/test_multi_agent.py -v

# 运行所有测试（包含 agent e2e）
pytest -m real_llm -v
```
