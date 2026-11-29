# 对外契约 v1

这份文件是 App、语音端、任务运行时共同的**唯一事实来源**。
实现方是 `rana/api.py`；一致性由 `rana/tests/test_contract.py` 守住——改接口必须同时改这里和测试。

## 0. 总则

- 基址：`http(s)://NAS_HOST:8088`，接口前缀 `/api/v1`；WebSocket 用 `ws(s)://`。
- 认证：v1 只在局域网内使用，**不做鉴权**。任何暴露到公网的前提是先加鉴权层。
- 版本：`/api/v1` 内只做**向后兼容的增量修改**（新增字段、新增事件类型）；
  破坏性变更必须新开 `/api/v2`。
- 时间：ISO 8601，带时区，UTC 存储。
- 所有 `text` 字段是 UTF-8 明文；音频单独走 base64 或二进制帧。

## 1. TurnEvent（会话事件）

所有会话类接口最终都吐这同一种事件，字段固定五个：

| 字段 | 类型 | 说明 |
| --- | --- | --- |
| `kind` | string | 见下表 |
| `agent` | string | 谁产生的（`管家` / `执行员`） |
| `text` | string | 文本增量或最终答案 |
| `tool` | string | 工具名（仅 `tool_call` 有） |
| `detail` | string | 工具参数 / 结果摘要（截断到 400 字符） |

`kind` 取值（**新增类型不算破坏性变更，客户端必须忽略不认识的 kind**）：

| kind | 含义 |
| --- | --- |
| `turn_started` | 一轮开始 |
| `agent_switch` | 当前说话的 agent 变了 |
| `text_delta` | 主 agent 的流式文本片段 |
| `tool_call` | 某 agent 发起工具调用 |
| `tool_result` | 工具返回 |
| `approval_required` | 预留：v1 不审批，正常不会出现 |
| `turn_finished` | 一轮结束，`text` 是最终答复 |
| `turn_cancelled` | 被用户打断 |
| `turn_failed` | 失败，`detail` 是错误摘要 |

## 2. 会话

### `POST /api/v1/chat`

```json
请求 {"conversation_id": "default", "text": "看一下工作区"}
响应 {"conversation_id": "default", "reply": "…", "events": [TurnEvent, …]}
```

非流式，等整轮跑完才返回。适合任务运行时和调试；App 用下面的 WS。

### `WS /ws/chat?conversation_id=…`

客户端发：

```json
{"type": "text", "text": "看一下工作区"}
{"type": "cancel"}
```

服务端发：`TurnEvent`（直接平铺的 JSON，不是包在 `{"type":"event"}` 里）。

- 一条连接内可连续多轮；同一时刻只跑一轮，后续输入排队；
- `cancel` 立刻生效：取消当前轮、掐掉 executor 里的子进程、把该轮的 `turn_cancelled` 发出。

## 3. 语音

### `WS /ws/voice?conversation_id=…&sample_rate=24000`

客户端发：

- **二进制帧**：裸 PCM16，单声道，采样率取 query 参数（默认 24000）；
- `{"type":"end"}`：一句话说完了；
- `{"type":"cancel"}`：用户打断。

服务端发：

```json
{"type":"transcript","text":"识别出来的话"}
{"type":"event","kind":"…","agent":"…","text":"…","tool":"…","detail":"…"}
{"type":"speak","text":"要念的话","audio_base64":"…"}   // PCM16 24kHz
{"type":"speak_end"}
{"type":"cancelled"}
```

- `speak` 的台词已做清洗：无 markdown、无绝对路径、单条 ≤120 字；
- 语音通道的答复受 40 字预算约束，和文本通道不同；
- 收到 `cancelled` 后客户端应立刻停止本地播放，并丢弃后续 `speak`。

### `POST /api/v1/voice/turn`

```json
请求 {"conversation_id":"default","audio_base64":"…","format":"pcm16","sample_rate":24000}
响应 {"conversation_id":"…","transcript":"…","reply":"…",
      "utterances":[{"text":"…","audio_base64":"…"}]}
```

非流式版本，用于验证链路；`format` 支持 `pcm16` / `wav` / `mp3`。

## 4. 记忆

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/api/v1/memories?k=50` | `{tokenizer, count, items:[str]}`，按写入时间倒序 |
| `POST` | `/api/v1/memories` | `{content, source?}` → `{id, count}` |

记忆是**跨会话**的；召回发生在每一轮开始前，用户不需要显式查询。

## 5. 任务与日程

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `POST` | `/api/v1/tasks` | `{prompt, conversation_id?, priority?, max_attempts?, run_after?, idempotency_key?}` → `{id, status, run_after}` |
| `GET` | `/api/v1/tasks?status=&limit=` | `{items:[{id,status,prompt,attempts,origin,result,last_error,updated_at}], count}` |
| `POST` | `/api/v1/tasks/{id}/cancel` | `{id, status}`；不存在返回 404 |
| `POST` | `/api/v1/schedules` | `{title, prompt, cron, conversation_id?, timezone?}` |
| `GET` | `/api/v1/schedules` | `{items:[…], count}` |

- 任务状态机：`queued → running → done | failed | cancelled`；
- `idempotency_key` 相同则返回同一条任务（唯一索引保证，并发安全）；
- 日程触发时生成一个任务，任务的 `origin` 是 `schedule:<id>`。

## 6. 系统

| 方法 | 路径 | 说明 |
| --- | --- | --- |
| `GET` | `/healthz` | `{"status":"ok"}` |

## 7. 错误

- 4xx 用 FastAPI 默认结构 `{"detail": …}`；
- 5xx 表示服务端异常，客户端应退避重试；
- 工具失败**不是** HTTP 错误：它作为 `tool_result` 的内容回到模型，由模型决定重试或改道。
